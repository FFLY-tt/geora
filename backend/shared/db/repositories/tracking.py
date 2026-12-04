"""
Paid tracking: the question set of a workspace, the rounds that measure it, their answers and the locked baseline.

A tracking set is a draft until a person approves it, and then it never changes (a trigger refuses it). A round is taken by a
worker like a diagnosis job (SELECT ... FOR UPDATE SKIP LOCKED, a heartbeat, a limited number of tries). Its answers are stored
one by one and never changed, so a round that starts again asks only for what is missing and pays for nothing twice.
"""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from shared.db.models import QuestionSetReview, TrackingAnswer, TrackingBaseline, TrackingRound, TrackingSchedule, TrackingSet
from shared.db.repositories.question_sets import DraftExists, NoDraft, StaleDraft
from shared.db.session import session_scope

__all__ = ["DraftExists", "NoDraft", "StaleDraft", "LostRound", "BaselineLocked"]


# How long an old question set keeps running next to the new one (docs/08, section 3.1).
PARALLEL_DAYS = 28


class LostRound(Exception):
    """This worker no longer owns the round."""


class BaselineLocked(Exception):
    """The baseline of this tracking set is already locked."""


def review_key(workspace_id: int) -> str:
    """The key under which the review log (question_set_reviews) keeps what happened to the tracking set of a workspace."""
    return f"tracking:{workspace_id}"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _lock_workspace(session, workspace_id: int) -> None:
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"tracking_sets:{workspace_id}"})


def _log(session, workspace_id: int, version: int, actor: str, action: str, detail: dict | None = None) -> None:
    session.add(QuestionSetReview(category_id=review_key(workspace_id), version=version, actor=actor, action=action, detail=detail or {}))


def _set(row: TrackingSet) -> dict:
    return {
        "id": row.id, "workspace_id": row.workspace_id, "version": row.version, "status": row.status, "category_id": row.category_id,
        "category_version": row.category_version, "questions": [dict(q) for q in row.questions], "revision": row.details.get("revision", 0),
        "details": dict(row.details), "created_at": row.created_at.isoformat(),
    }


# -- sets ----------------------------------------------------------------------------------------------------------------


def get_set(set_id: int) -> dict | None:
    with session_scope() as session:
        row = session.get(TrackingSet, set_id)
        return _set(row) if row else None


def get_active(workspace_id: int) -> dict | None:
    with session_scope() as session:
        row = session.scalars(select(TrackingSet).where(TrackingSet.workspace_id == workspace_id, TrackingSet.status == "active")).first()
        return _set(row) if row else None


def get_previous(workspace_id: int) -> dict | None:
    """The old version that still runs next to the new one, or None."""
    with session_scope() as session:
        row = session.scalars(select(TrackingSet).where(TrackingSet.workspace_id == workspace_id, TrackingSet.status == "previous")).first()
        return _set(row) if row else None


def get_draft(workspace_id: int) -> dict | None:
    with session_scope() as session:
        row = session.scalars(select(TrackingSet).where(TrackingSet.workspace_id == workspace_id, TrackingSet.status == "draft")).first()
        return _set(row) if row else None


def _draft_row(session, workspace_id: int) -> TrackingSet | None:
    return session.scalars(
        select(TrackingSet).where(TrackingSet.workspace_id == workspace_id, TrackingSet.status == "draft").with_for_update()
    ).first()


def add_draft(workspace_id: int, category_id: str, category_version: int, questions: list[dict], details: dict, actor: str) -> dict:
    """Store a new draft. One draft at a time (DraftExists)."""
    with session_scope() as session:
        _lock_workspace(session, workspace_id)
        if session.scalars(select(TrackingSet.id).where(TrackingSet.workspace_id == workspace_id, TrackingSet.status == "draft")).first():
            raise DraftExists(workspace_id)
        version = (session.scalar(select(func.max(TrackingSet.version)).where(TrackingSet.workspace_id == workspace_id)) or 0) + 1
        row = TrackingSet(
            workspace_id=workspace_id, version=version, status="draft", category_id=category_id, category_version=category_version,
            questions=questions, details={**details, "revision": 0},
        )
        session.add(row)
        _log(session, workspace_id, version, actor, "draft_created", {"questions": len(questions)})
        session.flush()
        return _set(row)


def update_draft(workspace_id: int, revision: int, actor: str, action: str, questions: list[dict], detail: dict) -> dict:
    """Change the questions of the draft. The page must have loaded `revision`, or nothing is saved (StaleDraft)."""
    with session_scope() as session:
        row = _draft_row(session, workspace_id)
        if row is None:
            raise NoDraft(workspace_id)
        if row.details.get("revision", 0) != revision:
            raise StaleDraft(workspace_id)
        row.questions = questions
        row.details = {**row.details, "revision": revision + 1}
        _log(session, workspace_id, row.version, actor, action, detail)
        session.flush()
        return _set(row)


def approve_draft(workspace_id: int, revision: int, actor: str) -> dict:
    """Lock the draft as the active set; the old active set is retired. Locked for ever."""
    with session_scope() as session:
        _lock_workspace(session, workspace_id)
        row = _draft_row(session, workspace_id)
        if row is None:
            raise NoDraft(workspace_id)
        if row.details.get("revision", 0) != revision:
            raise StaleDraft(workspace_id)
        old = session.scalars(select(TrackingSet).where(TrackingSet.workspace_id == workspace_id, TrackingSet.status == "active").with_for_update()).first()
        if old is not None:
            # An old set with a locked baseline, in a workspace that is tracked, keeps running for PARALLEL_DAYS next to the new one.
            schedule = session.get(TrackingSchedule, workspace_id)
            has_baseline = session.scalars(select(TrackingBaseline.id).where(TrackingBaseline.set_id == old.id)).first() is not None
            parallel = schedule is not None and has_baseline and schedule.parallel_set_id is None
            old.status = "previous" if parallel else "retired"
            session.flush()
            if parallel:
                schedule.parallel_set_id, schedule.parallel_until = old.id, _utcnow() + timedelta(days=PARALLEL_DAYS)
                schedule.updated_at = _utcnow()
        row.details = {**row.details, "approved_by": actor, "approved_at": _utcnow().isoformat()}
        row.status = "active"
        _log(session, workspace_id, row.version, actor, "approved", {"questions": [q["text"] for q in row.questions], "old_set_runs_on": old is not None and old.status == "previous"})
        session.flush()
        return _set(row)


def discard_draft(workspace_id: int, actor: str) -> int:
    with session_scope() as session:
        row = _draft_row(session, workspace_id)
        if row is None:
            raise NoDraft(workspace_id)
        version = row.version
        _log(session, workspace_id, version, actor, "discarded", {})
        session.delete(row)
        return version


def list_reviews(workspace_id: int) -> list[dict]:
    with session_scope() as session:
        rows = session.scalars(select(QuestionSetReview).where(QuestionSetReview.category_id == review_key(workspace_id)).order_by(QuestionSetReview.id)).all()
        return [{"version": r.version, "actor": r.actor, "action": r.action, "detail": r.detail, "at": r.created_at.isoformat()} for r in rows]


# -- rounds --------------------------------------------------------------------------------------------------------------


def _round(row: TrackingRound) -> dict:
    return {
        "id": row.id, "workspace_id": row.workspace_id, "set_id": row.set_id, "kind": row.kind, "seq": row.seq, "engine": row.engine,
        "period_key": row.period_key, "status": row.status, "attempts": row.attempts, "error_reason": row.error_reason, "summary": dict(row.summary or {}),
        "created_at": row.created_at.isoformat(), "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
    }


def start_round(workspace_id: int, set_id: int, kind: str, seq: int, engine: str) -> tuple[dict, bool]:
    """Add a queued round, or return the one that already exists for (set, kind, seq). Returns (round, created). A double click adds nothing."""
    with session_scope() as session:
        inserted = session.scalars(
            insert(TrackingRound)
            .values(id=str(uuid.uuid4()), workspace_id=workspace_id, set_id=set_id, kind=kind, seq=seq, engine=engine)
            .on_conflict_do_nothing(constraint="uq_tracking_rounds_set_id_kind_seq")
            .returning(TrackingRound)
        ).first()
        if inserted is not None:
            return _round(inserted), True
        row = session.scalars(select(TrackingRound).where(TrackingRound.set_id == set_id, TrackingRound.kind == kind, TrackingRound.seq == seq)).one()
        return _round(row), False


def list_sets(workspace_id: int, statuses: tuple[str, ...]) -> list[dict]:
    """The sets of a workspace with one of these statuses, oldest version first."""
    with session_scope() as session:
        rows = session.scalars(
            select(TrackingSet).where(TrackingSet.workspace_id == workspace_id, TrackingSet.status.in_(statuses)).order_by(TrackingSet.version)
        ).all()
        return [_set(r) for r in rows]


def add_to_summary(round_id: str, key: str, value) -> None:
    """Add one key to the summary of a finished round (the trend point). The answers of the round are not touched."""
    with session_scope() as session:
        row = session.scalars(select(TrackingRound).where(TrackingRound.id == round_id).with_for_update()).first()
        if row is not None:
            row.summary = {**(row.summary or {}), key: value}


def get_round(round_id: str) -> dict | None:
    with session_scope() as session:
        row = session.get(TrackingRound, round_id)
        return _round(row) if row else None


def list_rounds(set_id: int) -> list[dict]:
    with session_scope() as session:
        rows = session.scalars(select(TrackingRound).where(TrackingRound.set_id == set_id).order_by(TrackingRound.kind, TrackingRound.seq)).all()
        return [_round(r) for r in rows]


def claim_next(worker_id: str, now: datetime | None = None) -> dict | None:
    now = now or _utcnow()
    with session_scope() as session:
        row = session.scalars(
            select(TrackingRound).where(TrackingRound.status == "queued", TrackingRound.run_after <= now)
            .order_by(TrackingRound.created_at, TrackingRound.id).with_for_update(skip_locked=True).limit(1)
        ).first()
        if row is None:
            return None
        row.status, row.locked_by, row.heartbeat_at = "running", worker_id, now
        row.started_at = row.started_at or now
        session.flush()
        return _round(row)


def _owned(session, round_id: str, worker_id: str, **values) -> None:
    result = session.execute(
        update(TrackingRound).where(TrackingRound.id == round_id, TrackingRound.locked_by == worker_id, TrackingRound.status == "running").values(**values)
    )
    if result.rowcount != 1:
        raise LostRound(round_id)


def heartbeat(round_id: str, worker_id: str) -> None:
    with session_scope() as session:
        _owned(session, round_id, worker_id, heartbeat_at=_utcnow())


def finish(round_id: str, worker_id: str, summary: dict) -> None:
    with session_scope() as session:
        _owned(session, round_id, worker_id, status="done", summary=summary, locked_by=None, finished_at=_utcnow(), error_reason=None)


def fail(round_id: str, worker_id: str, reason: str) -> None:
    with session_scope() as session:
        _owned(session, round_id, worker_id, status="failed", locked_by=None, finished_at=_utcnow(), error_reason=reason)


def retry_later(round_id: str, worker_id: str, delay: timedelta, max_attempts: int, reason: str) -> str:
    """Count the attempt. Under `max_attempts` the round goes back to the queue and keeps its answers; at the limit it ends as failed."""
    with session_scope() as session:
        row = session.scalars(select(TrackingRound).where(TrackingRound.id == round_id).with_for_update()).first()
        if row is None or row.locked_by != worker_id or row.status != "running":
            raise LostRound(round_id)
        row.attempts += 1
        if row.attempts >= max_attempts:
            row.status, row.locked_by, row.finished_at, row.error_reason = "failed", None, _utcnow(), reason
        else:
            row.status, row.locked_by, row.run_after = "queued", None, _utcnow() + delay
        return row.status


def release(round_id: str, worker_id: str) -> None:
    with session_scope() as session:
        _owned(session, round_id, worker_id, status="queued", locked_by=None, run_after=_utcnow())


def requeue_stale(timeout: timedelta, max_attempts: int, reason: str, now: datetime | None = None) -> list[str]:
    now = now or _utcnow()
    changed = []
    with session_scope() as session:
        rows = session.scalars(
            select(TrackingRound).where(TrackingRound.status == "running", TrackingRound.heartbeat_at < now - timeout).with_for_update(skip_locked=True)
        ).all()
        for row in rows:
            row.attempts += 1
            row.locked_by = None
            if row.attempts >= max_attempts:
                row.status, row.finished_at, row.error_reason = "failed", now, reason
            else:
                row.status, row.run_after = "queued", now
            changed.append(row.id)
    return changed


def retry_failed(round_id: str) -> bool:
    """A person asks to try a failed round again: it goes back to the queue with no tries used and keeps its answers. Returns False if it was not failed."""
    with session_scope() as session:
        result = session.execute(
            update(TrackingRound).where(TrackingRound.id == round_id, TrackingRound.status == "failed")
            .values(status="queued", attempts=0, error_reason=None, finished_at=None, run_after=_utcnow())
        )
        return result.rowcount == 1


# -- answers -------------------------------------------------------------------------------------------------------------


def add_answer(round_id: str, question_index: int, sample: int, *, answer_text: str, citations: list, is_hit: bool | None, classification: str, model_version: str) -> bool:
    """Store one answer. The same (round, question, sample) is stored once: a repeat adds nothing. Returns True when a row was added."""
    with session_scope() as session:
        result = session.execute(
            insert(TrackingAnswer)
            .values(
                round_id=round_id, question_index=question_index, sample=sample, answer_text=answer_text, citations=citations,
                is_hit=is_hit, classification=classification, model_version=model_version,
            )
            .on_conflict_do_nothing(constraint="uq_tracking_answers_round_id_question_index_sample")
            .returning(TrackingAnswer.id)
        )
        return result.first() is not None


def answers_of(round_id: str) -> list[dict]:
    with session_scope() as session:
        rows = session.scalars(select(TrackingAnswer).where(TrackingAnswer.round_id == round_id).order_by(TrackingAnswer.question_index, TrackingAnswer.sample)).all()
        return [
            {
                "question_index": r.question_index, "sample": r.sample, "answer_text": r.answer_text, "citations": list(r.citations),
                "is_hit": r.is_hit, "classification": r.classification, "model_version": r.model_version, "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]


# -- the baseline --------------------------------------------------------------------------------------------------------


def _baseline(row: TrackingBaseline) -> dict:
    return {
        "id": row.id, "workspace_id": row.workspace_id, "set_id": row.set_id, "round_ids": list(row.round_ids), "meta": dict(row.meta),
        "summary": dict(row.summary), "locked_at": row.locked_at.isoformat(),
    }


def get_baseline(set_id: int) -> dict | None:
    with session_scope() as session:
        row = session.scalars(select(TrackingBaseline).where(TrackingBaseline.set_id == set_id)).first()
        return _baseline(row) if row else None


def lock_baseline(workspace_id: int, set_id: int, round_ids: list[str], meta: dict, summary: dict) -> tuple[dict, bool]:
    """
    Lock the baseline of a tracking set. It happens once: asking again returns the baseline that is there and changes nothing.
    Returns (baseline, created).
    """
    with session_scope() as session:
        inserted = session.scalars(
            insert(TrackingBaseline).values(workspace_id=workspace_id, set_id=set_id, round_ids=round_ids, meta=meta, summary=summary)
            .on_conflict_do_nothing(index_elements=["set_id"]).returning(TrackingBaseline)
        ).first()
        if inserted is not None:
            return _baseline(inserted), True
        return _baseline(session.scalars(select(TrackingBaseline).where(TrackingBaseline.set_id == set_id)).one()), False


# -- the weekly schedule -------------------------------------------------------------------------------------------------


def _schedule(row: TrackingSchedule) -> dict:
    return {
        "workspace_id": row.workspace_id, "state": row.state, "weekday": row.weekday, "hour": row.hour, "timezone": row.timezone,
        "started_at": row.started_at.isoformat(), "paused_at": row.paused_at.isoformat() if row.paused_at else None,
        "parallel_set_id": row.parallel_set_id, "parallel_until": row.parallel_until.isoformat() if row.parallel_until else None,
    }


def get_schedule(workspace_id: int) -> dict | None:
    with session_scope() as session:
        row = session.get(TrackingSchedule, workspace_id)
        return _schedule(row) if row else None


def list_schedules(state: str = "active") -> list[dict]:
    with session_scope() as session:
        return [_schedule(r) for r in session.scalars(select(TrackingSchedule).where(TrackingSchedule.state == state).order_by(TrackingSchedule.workspace_id))]


def ensure_schedule(workspace_id: int, now: datetime | None = None) -> tuple[dict, bool]:
    """Start the weekly tracking of a workspace once. Asking again returns the schedule that is there. Returns (schedule, created)."""
    with session_scope() as session:
        inserted = session.scalars(
            insert(TrackingSchedule).values(workspace_id=workspace_id, started_at=now or _utcnow())
            .on_conflict_do_nothing(index_elements=["workspace_id"]).returning(TrackingSchedule)
        ).first()
        if inserted is not None:
            return _schedule(inserted), True
        return _schedule(session.get(TrackingSchedule, workspace_id)), False


def change_schedule(workspace_id: int, **values) -> dict:
    """Change weekday, hour, timezone or state. A resumed schedule counts its slots from now, so the weeks of a pause are not made up."""
    with session_scope() as session:
        row = session.scalars(select(TrackingSchedule).where(TrackingSchedule.workspace_id == workspace_id).with_for_update()).first()
        if row is None:
            raise KeyError(workspace_id)
        state = values.get("state")
        if state == "paused" and row.state != "paused":
            row.paused_at = _utcnow()
        if state == "active" and row.state != "active":
            row.paused_at, row.started_at = None, _utcnow()
        for key, value in values.items():
            setattr(row, key, value)
        row.updated_at = _utcnow()
        session.flush()
        return _schedule(row)


def clear_parallel(workspace_id: int) -> None:
    with session_scope() as session:
        row = session.get(TrackingSchedule, workspace_id)
        if row is not None:
            row.parallel_set_id, row.parallel_until, row.updated_at = None, None, _utcnow()


def retire_set(set_id: int) -> None:
    """A set that ran next to a new one is retired for good."""
    with session_scope() as session:
        session.execute(update(TrackingSet).where(TrackingSet.id == set_id, TrackingSet.status == "previous").values(status="retired"))


def start_weekly_round(workspace_id: int, set_id: int, period_key: str, engine: str, *, skipped_reason: str | None = None) -> tuple[dict, bool]:
    """
    Add the round of one week for a set, or return the one that is there. One round per set and week: the unique index decides, so
    two workers that look at the same moment make one round. With `skipped_reason` the week is recorded as skipped and nothing runs.
    Returns (round, created).
    """
    with session_scope() as session:
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"tracking_rounds:{set_id}"})
        found = session.scalars(select(TrackingRound).where(TrackingRound.set_id == set_id, TrackingRound.period_key == period_key)).first()
        if found is not None:
            return _round(found), False
        seq = (session.scalar(select(func.max(TrackingRound.seq)).where(TrackingRound.set_id == set_id, TrackingRound.kind == "weekly")) or 0) + 1
        values = {"status": "skipped", "error_reason": skipped_reason, "finished_at": _utcnow()} if skipped_reason else {}
        row = TrackingRound(id=str(uuid.uuid4()), workspace_id=workspace_id, set_id=set_id, kind="weekly", seq=seq, engine=engine, period_key=period_key, **values)
        session.add(row)
        session.flush()
        return _round(row), True
