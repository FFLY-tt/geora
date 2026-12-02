"""
Versions of the buyer questions of each category.

A version is added and never edited. The one in use is the active version, and a category has at most one
(a partial unique index and a trigger in the migration make the database refuse anything else). The functions
here return the same record shape the file based store used to return, so the engines do not change.
"""

import re
from datetime import datetime, timezone

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from shared.db.models import QuestionSet, QuestionSetReview
from shared.db.repositories import jobs
from shared.db.session import session_scope

# Keys of a version record that are kept in the `review` column. Everything else except the questions
# and the version number is kept in `details`.
_REVIEW_KEYS = ("status", "auto_check")


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "category"


def _lock_categories(session: Session) -> None:
    """Make writers of question sets take turns, so two requests cannot both create the same category or version."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext('question_sets'))"))


def _record(row: QuestionSet) -> dict:
    """The version record as the engines know it: details, review, questions and version number."""
    return {**row.details, **row.review, "questions": list(row.questions), "version": row.version}


def _columns(version_record: dict) -> dict:
    review = {key: version_record[key] for key in _REVIEW_KEYS if key in version_record}
    skip = {*_REVIEW_KEYS, "questions", "version"}
    return {
        "questions": list(version_record["questions"]),
        "review": review,
        "details": {key: value for key, value in version_record.items() if key not in skip},
    }


def _rows_of(session: Session, category_id: str) -> list[QuestionSet]:
    return list(session.scalars(select(QuestionSet).where(QuestionSet.category_id == category_id).order_by(QuestionSet.version)))


def _category(rows: list[QuestionSet]) -> dict | None:
    if not rows:
        return None
    active = next((row for row in rows if row.status == "active"), None)
    return {
        "category_name": rows[-1].category_name,
        "category_description": rows[-1].category_description,
        "current_version": active.version if active else None,
        "versions": [_record(row) for row in rows if row.status != "draft"],
    }


def get_category(category_id: str) -> dict | None:
    """{category_name, category_description, current_version, versions: [records]} or None."""
    with session_scope() as session:
        return _category(_rows_of(session, category_id))


def list_categories() -> list[dict]:
    """Every category as {category_id, category_name, category_description}, sorted by id."""
    with session_scope() as session:
        rows = session.execute(
            select(QuestionSet.category_id, QuestionSet.category_name, QuestionSet.category_description)
            .distinct(QuestionSet.category_id)
            .order_by(QuestionSet.category_id, QuestionSet.version.desc())
        ).all()
        return [{"category_id": cid, "category_name": name, "category_description": desc} for cid, name, desc in rows]


def create_category(category_name: str, category_description: str, version_record: dict, source: str = "generated") -> str:
    """
    Store a new category with `version_record` as its active version 1 and return its id. A category with
    exactly the same description is reused and nothing is written. A taken id gets a number added.
    """
    with session_scope() as session:
        _lock_categories(session)
        existing = session.scalars(select(QuestionSet.category_id).where(QuestionSet.category_description == category_description)).first()
        if existing:
            return existing
        taken = set(session.scalars(select(QuestionSet.category_id).distinct()))
        base = _slug(category_name)
        category_id, suffix = base, 2
        while category_id in taken:
            category_id = f"{base}-{suffix}"
            suffix += 1
        session.add(QuestionSet(
            category_id=category_id, version=1, category_name=category_name, category_description=category_description,
            status="active", source=source, **_columns(version_record),
        ))
        return category_id


def add_version(category_id: str, version_record: dict, source: str = "generated") -> int:
    """Add `version_record` as the next version of `category_id`, make it the active one and retire the old one. Raises KeyError for an unknown category."""
    with session_scope() as session:
        _lock_categories(session)
        rows = _rows_of(session, category_id)
        if not rows:
            raise KeyError(category_id)
        new_version = max(row.version for row in rows) + 1
        # Retire first: the unique index allows one active version at any moment.
        session.execute(update(QuestionSet).where(QuestionSet.category_id == category_id, QuestionSet.status == "active").values(status="retired"))
        session.add(QuestionSet(
            category_id=category_id, version=new_version, category_name=rows[-1].category_name,
            category_description=rows[-1].category_description, status="active", source=source, **_columns(version_record),
        ))
        return new_version


def import_version(category_id: str, category_name: str, category_description: str, version_record: dict, active: bool) -> str:
    """
    Store one seed version if its (category, version) is not there yet. Returns "added", "already_there", or
    "different" when the stored version differs from `version_record` (it is never changed).
    """
    version = version_record["version"]
    with session_scope() as session:
        _lock_categories(session)
        row = session.scalars(select(QuestionSet).where(QuestionSet.category_id == category_id, QuestionSet.version == version)).first()
        if row is not None:
            same = _record(row) == version_record and row.category_name == category_name and row.category_description == category_description
            return "already_there" if same else "different"
        session.add(QuestionSet(
            category_id=category_id, version=version, category_name=category_name, category_description=category_description,
            status="active" if active else "retired", source="seed", **_columns(version_record),
        ))
        return "added"


# -- drafts: a version that people review before it is locked --------------------------------------------------------------


NO_QUESTIONS_REASON = "We could not get the questions ready for this website. Please try again in a few minutes."


class DraftExists(Exception):
    """The category already has a draft. Approve it or throw it away first."""


class NoDraft(Exception):
    """The category has no draft."""


class StaleDraft(Exception):
    """The draft was changed by someone else after the page was loaded."""


def _log(session: Session, category_id: str, version: int, actor: str, action: str, detail: dict | None = None) -> None:
    session.add(QuestionSetReview(category_id=category_id, version=version, actor=actor, action=action, detail=detail or {}))


def _draft_row(session: Session, category_id: str, lock: bool = False) -> QuestionSet | None:
    query = select(QuestionSet).where(QuestionSet.category_id == category_id, QuestionSet.status == "draft")
    return session.scalars(query.with_for_update() if lock else query).first()


def _draft_view(row: QuestionSet) -> dict:
    return {
        "category_id": row.category_id, "category_name": row.category_name, "category_description": row.category_description,
        "revision": row.details.get("revision", 0), **_record(row),
    }


def add_draft(category_id: str, version_record: dict, actor: str) -> int:
    """Store `version_record` as the draft of a category: the next version number, not active, open to changes. One draft at a time."""
    with session_scope() as session:
        _lock_categories(session)
        rows = _rows_of(session, category_id)
        if not rows:
            raise KeyError(category_id)
        if any(row.status == "draft" for row in rows):
            raise DraftExists(category_id)
        version = max(row.version for row in rows) + 1
        columns = _columns(version_record)
        columns["details"] = {**columns["details"], "revision": 0}
        session.add(QuestionSet(
            category_id=category_id, version=version, category_name=rows[-1].category_name,
            category_description=rows[-1].category_description, status="draft", source="generated", **columns,
        ))
        _log(session, category_id, version, actor, "draft_created", {"questions": len(version_record["questions"])})
        return version


def create_category_draft(category_name: str, category_description: str, version_record: dict, actor: str = "system") -> str:
    """
    Store a new category whose first version is a draft: nothing is active, so no diagnosis uses it until a person approves it.
    A category with exactly the same description is reused and nothing is written. Returns the category id.
    """
    with session_scope() as session:
        _lock_categories(session)
        existing = session.scalars(select(QuestionSet.category_id).where(QuestionSet.category_description == category_description)).first()
        if existing:
            return existing
        taken = set(session.scalars(select(QuestionSet.category_id).distinct()))
        base = _slug(category_name)
        category_id, suffix = base, 2
        while category_id in taken:
            category_id = f"{base}-{suffix}"
            suffix += 1
        columns = _columns(version_record)
        columns["details"] = {**columns["details"], "revision": 0}
        session.add(QuestionSet(
            category_id=category_id, version=1, category_name=category_name, category_description=category_description,
            status="draft", source="generated", **columns,
        ))
        _log(session, category_id, 1, actor, "draft_created", {"questions": len(version_record["questions"]), "new_category": True})
        return category_id


def has_active_or_draft(category_id: str) -> tuple[bool, bool]:
    """(the category has an active version, the category has a draft)."""
    with session_scope() as session:
        statuses = set(session.scalars(select(QuestionSet.status).where(QuestionSet.category_id == category_id)))
        return "active" in statuses, "draft" in statuses


def get_draft(category_id: str) -> dict | None:
    with session_scope() as session:
        row = _draft_row(session, category_id)
        return _draft_view(row) if row else None


def update_draft(category_id: str, revision: int, actor: str, action: str, questions: list, detail: dict, details_patch: dict | None = None) -> dict:
    """
    Change the questions of the draft. `revision` is the one the page loaded: when someone else changed the draft since,
    nothing is saved (StaleDraft). The change is written to the review log with who made it.
    """
    with session_scope() as session:
        row = _draft_row(session, category_id, lock=True)
        if row is None:
            raise NoDraft(category_id)
        if row.details.get("revision", 0) != revision:
            raise StaleDraft(category_id)
        row.questions = list(questions)
        row.details = {**row.details, **(details_patch or {}), "revision": revision + 1}
        _log(session, category_id, row.version, actor, action, detail)
        session.flush()
        return _draft_view(row)


def approve_draft(category_id: str, revision: int, actor: str) -> int:
    """Lock the draft: the old active version is retired and the draft becomes the active one. It can never be changed again."""
    with session_scope() as session:
        _lock_categories(session)
        row = _draft_row(session, category_id, lock=True)
        if row is None:
            raise NoDraft(category_id)
        if row.details.get("revision", 0) != revision:
            raise StaleDraft(category_id)
        session.execute(update(QuestionSet).where(QuestionSet.category_id == category_id, QuestionSet.status == "active").values(status="retired"))
        row.details = {**row.details, "approved_by": actor, "approved_at": datetime.now(timezone.utc).isoformat()}
        row.review = {**row.review, "status": "frozen"}
        row.status = "active"
        _log(session, category_id, row.version, actor, "approved", {"questions": list(row.questions)})
        # Diagnoses that waited for these questions go back in the queue in the same transaction.
        released = jobs.release_for_category(session, category_id)
        if released:
            _log(session, category_id, row.version, actor, "diagnoses_released", {"count": len(released)})
        return row.version


def replace_draft(category_id: str, revision: int, version_record: dict, actor: str) -> int:
    """
    Throw the current draft away and store `version_record` as the new draft, in one transaction: there is never a moment with no
    draft, and a draft that someone changed since the page was loaded is not thrown away (StaleDraft). The log keeps both steps.
    Returns the version of the new draft.
    """
    with session_scope() as session:
        _lock_categories(session)
        old = _draft_row(session, category_id, lock=True)
        if old is None:
            raise NoDraft(category_id)
        if old.details.get("revision", 0) != revision:
            raise StaleDraft(category_id)
        _log(session, category_id, old.version, actor, "draft_replaced", {"questions": list(old.questions)})
        name, description, version = old.category_name, old.category_description, old.version
        session.delete(old)
        session.flush()
        columns = _columns(version_record)
        # The revision goes on counting, so a page that still shows the old draft is refused, never silently served the new one.
        columns["details"] = {**columns["details"], "revision": revision + 1}
        session.add(QuestionSet(
            category_id=category_id, version=version, category_name=name, category_description=description,
            status="draft", source="generated", **columns,
        ))
        _log(session, category_id, version, actor, "draft_created", {"questions": len(version_record["questions"]), "replaces_a_draft": True})
        return version


def discard_draft(category_id: str, actor: str) -> int:
    """Throw the draft away. Only a draft can be deleted. Returns its version."""
    with session_scope() as session:
        row = _draft_row(session, category_id, lock=True)
        if row is None:
            raise NoDraft(category_id)
        version = row.version
        _log(session, category_id, version, actor, "discarded", {})
        session.delete(row)
        session.flush()
        if not _rows_of(session, category_id):
            # A new kind of product that was never approved: the diagnoses that waited for it cannot go on.
            jobs.fail_waiting(session, category_id, NO_QUESTIONS_REASON)
        return version


def list_reviews(category_id: str) -> list[dict]:
    with session_scope() as session:
        rows = session.scalars(select(QuestionSetReview).where(QuestionSetReview.category_id == category_id).order_by(QuestionSetReview.id)).all()
        return [{"version": r.version, "actor": r.actor, "action": r.action, "detail": r.detail, "at": r.created_at.isoformat()} for r in rows]
