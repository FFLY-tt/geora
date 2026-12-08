"""
The queue of background work for the digital employee: planning the tasks of a diagnosis and writing the draft of a
task. It works like the diagnosis queue (jobs.py): a worker takes a job with SELECT ... FOR UPDATE SKIP LOCKED, every
change a worker makes names the worker, and a worker that lost its job changes nothing and gets LostJob. A job_key
that is queued or running exists once, so a double click or a retry of the browser shares one job.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert

from shared.db.models import AgentJob
from shared.db.session import session_scope

ACTIVE = ("queued", "running")
KINDS = ("plan", "write_draft", "publish_wordpress", "recheck_draft", "make_fix_tickets", "verify_ticket", "apply_ticket")


class LostJob(Exception):
    """This worker no longer owns the job: it was put back in the queue or finished by someone else."""


@dataclass(frozen=True)
class AgentJobView:
    id: str
    kind: str
    workspace_id: int
    job_key: str
    payload: dict
    status: str
    attempts: int
    result: dict | None
    error_reason: str | None
    created_at: datetime
    finished_at: datetime | None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _view(row: AgentJob) -> AgentJobView:
    return AgentJobView(
        row.id, row.kind, row.workspace_id, row.job_key, dict(row.payload or {}), row.status, row.attempts,
        row.result, row.error_reason, row.created_at, row.finished_at,
    )


def enqueue(kind: str, workspace_id: int, job_key: str, payload: dict) -> tuple[AgentJobView, bool]:
    """Add a job, or return the queued or running job that has this key. Returns (job, created). A unique index decides a race."""
    if kind not in KINDS:
        raise ValueError(f"Unknown job kind {kind}")
    for _ in range(3):
        with session_scope() as session:
            inserted = session.scalars(
                insert(AgentJob)
                .values(id=str(uuid.uuid4()), kind=kind, workspace_id=workspace_id, job_key=job_key, payload=payload, status="queued")
                .on_conflict_do_nothing(index_elements=["job_key"], index_where=text("status IN ('queued', 'running')"))
                .returning(AgentJob)
            ).first()
            if inserted is not None:
                return _view(inserted), True
            existing = session.scalars(select(AgentJob).where(AgentJob.job_key == job_key, AgentJob.status.in_(ACTIVE))).first()
            if existing is not None:
                return _view(existing), False
        # The running job ended between the two statements: try again.
    raise RuntimeError("could not add the job")


def get(job_id: str) -> AgentJobView | None:
    with session_scope() as session:
        row = session.get(AgentJob, job_id)
        return _view(row) if row else None


def latest_for_key(job_key: str) -> AgentJobView | None:
    """The newest job with this key, active or ended."""
    with session_scope() as session:
        row = session.scalars(select(AgentJob).where(AgentJob.job_key == job_key).order_by(AgentJob.created_at.desc(), AgentJob.id).limit(1)).first()
        return _view(row) if row else None


def list_for_workspace(workspace_id: int, limit: int = 20) -> list[AgentJobView]:
    with session_scope() as session:
        rows = session.scalars(
            select(AgentJob).where(AgentJob.workspace_id == workspace_id).order_by(AgentJob.created_at.desc(), AgentJob.id).limit(limit)
        ).all()
        return [_view(r) for r in rows]


def claim_next(worker_id: str, now: datetime | None = None) -> AgentJobView | None:
    """Take the oldest job that is due. The row is locked, so another worker skips it."""
    now = now or _utcnow()
    with session_scope() as session:
        row = session.scalars(
            select(AgentJob).where(AgentJob.status == "queued", AgentJob.run_after <= now)
            .order_by(AgentJob.created_at, AgentJob.id).with_for_update(skip_locked=True).limit(1)
        ).first()
        if row is None:
            return None
        row.status, row.locked_by, row.heartbeat_at = "running", worker_id, now
        session.flush()
        return _view(row)


def _owned(session, job_id: str, worker_id: str, **values) -> None:
    result = session.execute(
        update(AgentJob).where(AgentJob.id == job_id, AgentJob.locked_by == worker_id, AgentJob.status == "running").values(**values)
    )
    if result.rowcount != 1:
        raise LostJob(job_id)


def heartbeat(job_id: str, worker_id: str) -> None:
    with session_scope() as session:
        _owned(session, job_id, worker_id, heartbeat_at=_utcnow())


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
        row = session.scalars(select(AgentJob).where(AgentJob.id == job_id).with_for_update()).first()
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
            select(AgentJob).where(AgentJob.status == "running", AgentJob.heartbeat_at < now - timeout).with_for_update(skip_locked=True)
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
