"""
The queue of drafts of question sets (see QuestionDraftJob). It works like the agent queue (agent_jobs.py): a worker takes a job with
SELECT ... FOR UPDATE SKIP LOCKED, every change a worker makes names the worker, and a worker that lost its job changes nothing and
gets LostJob. A category with a job that is queued or running has no second one: a double click or a retry of the browser shares it.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert

from shared.db.models import QuestionDraftJob
from shared.db.session import session_scope

ACTIVE = ("queued", "running")


class LostJob(Exception):
    """This worker no longer owns the job: it was put back in the queue or finished by someone else."""


@dataclass(frozen=True)
class DraftJobView:
    id: str
    category_id: str
    kind: str
    actor: str
    revision: int | None
    status: str
    attempts: int
    done: int
    total: int
    result: dict | None
    error_reason: str | None
    created_at: datetime
    finished_at: datetime | None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _view(row: QuestionDraftJob) -> DraftJobView:
    return DraftJobView(
        row.id, row.category_id, row.kind, row.actor, row.revision, row.status, row.attempts, row.done, row.total,
        row.result, row.error_reason, row.created_at, row.finished_at,
    )


def enqueue(category_id: str, kind: str, actor: str, revision: int | None = None) -> tuple[DraftJobView, bool]:
    """Add a job, or return the queued or running job of this category. Returns (job, created). A unique index decides a race."""
    for _ in range(3):
        with session_scope() as session:
            inserted = session.scalars(
                insert(QuestionDraftJob)
                .values(id=str(uuid.uuid4()), category_id=category_id, kind=kind, actor=actor, revision=revision, status="queued")
                .on_conflict_do_nothing(index_elements=["category_id"], index_where=text("status IN ('queued', 'running')"))
                .returning(QuestionDraftJob)
            ).first()
            if inserted is not None:
                return _view(inserted), True
            existing = session.scalars(select(QuestionDraftJob).where(QuestionDraftJob.category_id == category_id, QuestionDraftJob.status.in_(ACTIVE))).first()
            if existing is not None:
                return _view(existing), False
        # The running job ended between the two statements: try again.
    raise RuntimeError("could not add the job")


def latest(category_id: str) -> DraftJobView | None:
    """The newest job of the category, active or ended."""
    with session_scope() as session:
        row = session.scalars(
            select(QuestionDraftJob).where(QuestionDraftJob.category_id == category_id).order_by(QuestionDraftJob.created_at.desc(), QuestionDraftJob.id).limit(1)
        ).first()
        return _view(row) if row else None


def claim_next(worker_id: str, now: datetime | None = None) -> DraftJobView | None:
    """Take the oldest job that is due. The row is locked, so another worker skips it."""
    now = now or _utcnow()
    with session_scope() as session:
        row = session.scalars(
            select(QuestionDraftJob).where(QuestionDraftJob.status == "queued", QuestionDraftJob.run_after <= now)
            .order_by(QuestionDraftJob.created_at, QuestionDraftJob.id).with_for_update(skip_locked=True).limit(1)
        ).first()
        if row is None:
            return None
        row.status, row.locked_by, row.heartbeat_at, row.done = "running", worker_id, now, 0
        session.flush()
        return _view(row)


def _owned(session, job_id: str, worker_id: str, **values) -> None:
    result = session.execute(
        update(QuestionDraftJob).where(QuestionDraftJob.id == job_id, QuestionDraftJob.locked_by == worker_id, QuestionDraftJob.status == "running").values(**values)
    )
    if result.rowcount != 1:
        raise LostJob(job_id)


def heartbeat(job_id: str, worker_id: str) -> None:
    with session_scope() as session:
        _owned(session, job_id, worker_id, heartbeat_at=_utcnow())


def set_progress(job_id: str, worker_id: str, done: int) -> None:
    with session_scope() as session:
        _owned(session, job_id, worker_id, done=done, heartbeat_at=_utcnow())


def finish(job_id: str, worker_id: str, result: dict) -> None:
    with session_scope() as session:
        _owned(session, job_id, worker_id, status="done", result=result, locked_by=None, finished_at=_utcnow(), error_reason=None)


def fail(job_id: str, worker_id: str, reason: str) -> None:
    """End the job as failed with one plain sentence. No retry."""
    with session_scope() as session:
        _owned(session, job_id, worker_id, status="failed", locked_by=None, finished_at=_utcnow(), error_reason=reason)


def retry_later(job_id: str, worker_id: str, delay: timedelta, max_attempts: int, reason: str) -> str:
    """Count the attempt. Under `max_attempts` the job goes back after `delay`; at the limit it ends as failed with `reason`."""
    with session_scope() as session:
        row = session.scalars(select(QuestionDraftJob).where(QuestionDraftJob.id == job_id).with_for_update()).first()
        if row is None or row.locked_by != worker_id or row.status != "running":
            raise LostJob(job_id)
        row.attempts += 1
        if row.attempts >= max_attempts:
            row.status, row.locked_by, row.finished_at, row.error_reason = "failed", None, _utcnow(), reason
        else:
            row.status, row.locked_by, row.run_after = "queued", None, _utcnow() + delay
        return row.status


def release(job_id: str, worker_id: str) -> None:
    """The worker is stopping on purpose. The job goes back at once and the attempt is not counted."""
    with session_scope() as session:
        _owned(session, job_id, worker_id, status="queued", locked_by=None, run_after=_utcnow())


def requeue_stale(timeout: timedelta, max_attempts: int, reason: str, now: datetime | None = None) -> list[str]:
    """Running jobs with no heartbeat for `timeout` lost their worker: back to the queue with one more attempt, or failed at the limit."""
    now = now or _utcnow()
    changed = []
    with session_scope() as session:
        rows = session.scalars(
            select(QuestionDraftJob).where(QuestionDraftJob.status == "running", QuestionDraftJob.heartbeat_at < now - timeout).with_for_update(skip_locked=True)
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
