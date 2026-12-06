"""
The brand checks of a workspace (see BrandCheck): a queue and the results in one table. It works like the queue of question drafts:
a worker takes a job with SELECT ... FOR UPDATE SKIP LOCKED, every change a worker makes names the worker, and a worker that lost its
job changes nothing and gets LostJob. A workspace with a check that is queued or running has no second one, so a double click or a
retry of the browser shares it. At most MAX_PER_DAY checks start for a workspace in a UTC day, so the bill cannot grow without a limit.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from shared.db.models import BrandCheck
from shared.db.session import session_scope

ACTIVE = ("queued", "running")
MAX_PER_DAY = 5


class LostJob(Exception):
    """This worker no longer owns the check: it was put back in the queue or finished by someone else."""


class DailyLimit(Exception):
    """The workspace already started MAX_PER_DAY checks today."""


@dataclass(frozen=True)
class CheckView:
    id: str
    workspace_id: int
    actor: str
    status: str
    attempts: int
    engine: str | None
    answers: list | None
    tone: str | None
    tone_reason: str | None
    cost_usd: Decimal | None
    calls: int | None
    error_reason: str | None
    created_at: datetime
    finished_at: datetime | None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _view(row: BrandCheck) -> CheckView:
    return CheckView(
        row.id, row.workspace_id, row.actor, row.status, row.attempts, row.engine, row.answers, row.tone, row.tone_reason,
        row.cost_usd, row.calls, row.error_reason, row.created_at, row.finished_at,
    )


def enqueue(workspace_id: int, actor: str, now: datetime | None = None) -> tuple[CheckView, bool]:
    """Add a check, or return the queued or running check of this workspace. Returns (check, created). A unique index decides a race."""
    now = now or _utcnow()
    for _ in range(3):
        with session_scope() as session:
            existing = session.scalars(select(BrandCheck).where(BrandCheck.workspace_id == workspace_id, BrandCheck.status.in_(ACTIVE))).first()
            if existing is not None:
                return _view(existing), False
            today = now.replace(hour=0, minute=0, second=0, microsecond=0)
            started = session.scalar(select(func.count()).select_from(BrandCheck).where(BrandCheck.workspace_id == workspace_id, BrandCheck.created_at >= today))
            if started >= MAX_PER_DAY:
                raise DailyLimit(workspace_id)
            inserted = session.scalars(
                insert(BrandCheck).values(id=str(uuid.uuid4()), workspace_id=workspace_id, actor=actor, status="queued")
                .on_conflict_do_nothing(index_elements=["workspace_id"], index_where=text("status IN ('queued', 'running')")).returning(BrandCheck)
            ).first()
            if inserted is not None:
                return _view(inserted), True
        # Another request added one between the two statements: look again. The predicate is written out, not bound: after a few repeats the
        # driver prepares the statement, and a bound predicate no longer matches the partial index.
    raise RuntimeError("could not add the check")


def list_for_workspace(workspace_id: int, limit: int = 20) -> list[CheckView]:
    """The newest checks first, active or ended."""
    with session_scope() as session:
        rows = session.scalars(
            select(BrandCheck).where(BrandCheck.workspace_id == workspace_id).order_by(BrandCheck.created_at.desc(), BrandCheck.id).limit(limit)
        ).all()
        return [_view(r) for r in rows]


def get(check_id: str) -> CheckView | None:
    with session_scope() as session:
        row = session.get(BrandCheck, check_id)
        return _view(row) if row else None


def claim_next(worker_id: str, now: datetime | None = None) -> CheckView | None:
    """Take the oldest check that is due. The row is locked, so another worker skips it."""
    now = now or _utcnow()
    with session_scope() as session:
        row = session.scalars(
            select(BrandCheck).where(BrandCheck.status == "queued", BrandCheck.run_after <= now)
            .order_by(BrandCheck.created_at, BrandCheck.id).with_for_update(skip_locked=True).limit(1)
        ).first()
        if row is None:
            return None
        row.status, row.locked_by, row.heartbeat_at = "running", worker_id, now
        session.flush()
        return _view(row)


def _owned(session, check_id: str, worker_id: str, **values) -> None:
    result = session.execute(
        update(BrandCheck).where(BrandCheck.id == check_id, BrandCheck.locked_by == worker_id, BrandCheck.status == "running").values(**values)
    )
    if result.rowcount != 1:
        raise LostJob(check_id)


def heartbeat(check_id: str, worker_id: str) -> None:
    with session_scope() as session:
        _owned(session, check_id, worker_id, heartbeat_at=_utcnow())


def finish(check_id: str, worker_id: str, engine: str, answers: list, tone: str, tone_reason: str, cost_usd: Decimal, calls: int) -> None:
    with session_scope() as session:
        _owned(
            session, check_id, worker_id, status="done", engine=engine, answers=answers, tone=tone, tone_reason=tone_reason,
            cost_usd=cost_usd, calls=calls, locked_by=None, finished_at=_utcnow(), error_reason=None,
        )


def fail(check_id: str, worker_id: str, reason: str) -> None:
    """End the check as failed with one plain sentence. No retry."""
    with session_scope() as session:
        _owned(session, check_id, worker_id, status="failed", locked_by=None, finished_at=_utcnow(), error_reason=reason)


def retry_later(check_id: str, worker_id: str, delay: timedelta, max_attempts: int, reason: str) -> str:
    """Count the attempt. Under `max_attempts` the check goes back after `delay`; at the limit it ends as failed with `reason`."""
    with session_scope() as session:
        row = session.scalars(select(BrandCheck).where(BrandCheck.id == check_id).with_for_update()).first()
        if row is None or row.locked_by != worker_id or row.status != "running":
            raise LostJob(check_id)
        row.attempts += 1
        if row.attempts >= max_attempts:
            row.status, row.locked_by, row.finished_at, row.error_reason = "failed", None, _utcnow(), reason
        else:
            row.status, row.locked_by, row.run_after = "queued", None, _utcnow() + delay
        return row.status


def release(check_id: str, worker_id: str) -> None:
    """The worker is stopping on purpose. The check goes back at once and the attempt is not counted."""
    with session_scope() as session:
        _owned(session, check_id, worker_id, status="queued", locked_by=None, run_after=_utcnow())


def requeue_stale(timeout: timedelta, max_attempts: int, reason: str, now: datetime | None = None) -> list[str]:
    """Running checks with no heartbeat for `timeout` lost their worker: back to the queue with one more attempt, or failed at the limit."""
    now = now or _utcnow()
    changed = []
    with session_scope() as session:
        rows = session.scalars(
            select(BrandCheck).where(BrandCheck.status == "running", BrandCheck.heartbeat_at < now - timeout).with_for_update(skip_locked=True)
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
