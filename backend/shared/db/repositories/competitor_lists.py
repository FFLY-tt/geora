"""
The competitors of a category that tier 3 questions may name. The names found are candidates. A person keeps some of them,
adds others and removes others, and then approves the list. A list that is not approved is never used to write questions.
"""

from datetime import datetime, timezone

from sqlalchemy import select

from shared.db.models import CategoryCompetitors
from shared.db.session import session_scope


class NotApproved(Exception):
    """The competitor list of this category was not reviewed yet."""


class NameUnknown(ValueError):
    """A chosen name is not in the candidates."""


def _view(row: CategoryCompetitors) -> dict:
    return {
        "category_id": row.category_id, "candidates": list(row.candidates), "selected": list(row.selected), "status": row.status,
        "method_version": row.method_version, "reviewed_by": row.reviewed_by,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
    }


def get(category_id: str) -> dict | None:
    with session_scope() as session:
        row = session.get(CategoryCompetitors, category_id)
        return _view(row) if row else None


def save_candidates(category_id: str, candidates: list[dict], method_version: str) -> dict:
    """
    Store the names that were found. Names added by hand stay. A list that was approved stays approved with the same names kept:
    new candidates only show up as not kept, so a repeat of the search never changes what the person decided.
    """
    with session_scope() as session:
        row = session.get(CategoryCompetitors, category_id)
        now = datetime.now(timezone.utc)
        if row is None:
            row = CategoryCompetitors(category_id=category_id, candidates=candidates, selected=[], status="candidates", method_version=method_version)
            session.add(row)
        else:
            manual = [c for c in row.candidates if c.get("source") == "manual"]
            known = {c["name"].lower() for c in candidates}
            row.candidates = candidates + [c for c in manual if c["name"].lower() not in known]
            row.method_version, row.updated_at = method_version, now
        session.flush()
        return _view(row)


def review(category_id: str, selected: list[str], added: list[str], removed: list[str], reviewer: str) -> dict:
    """
    Remove names, add names by hand, keep some names, and approve the list. A kept name must be a candidate.
    """
    clean = lambda names: [" ".join(n.split()) for n in names if n and n.strip()]  # noqa: E731
    with session_scope() as session:
        row = session.get(CategoryCompetitors, category_id, with_for_update=True)
        if row is None:
            raise KeyError(category_id)
        drop = {n.lower() for n in clean(removed)}
        candidates = [c for c in row.candidates if c["name"].lower() not in drop]
        have = {c["name"].lower() for c in candidates}
        for name in clean(added):
            if name.lower() not in have:
                candidates.append({"name": name, "source": "manual", "mentions": 0})
                have.add(name.lower())
        by_lower = {c["name"].lower(): c["name"] for c in candidates}
        chosen: list[str] = []
        for name in clean(selected):
            if name.lower() not in by_lower:
                raise NameUnknown(name)
            if by_lower[name.lower()] not in chosen:
                chosen.append(by_lower[name.lower()])
        now = datetime.now(timezone.utc)
        row.candidates, row.selected, row.status = candidates, chosen, "approved"
        row.reviewed_by, row.reviewed_at, row.updated_at = reviewer, now, now
        session.flush()
        return _view(row)


def approved_names(category_id: str) -> list[str]:
    """The names a person kept. Raises NotApproved when the list was not reviewed."""
    found = get(category_id)
    if found is None or found["status"] != "approved":
        raise NotApproved(category_id)
    return found["selected"]
