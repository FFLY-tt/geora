"""
The diagnosis job queue. A worker takes a job with SELECT ... FOR UPDATE SKIP LOCKED, so two workers never
get the same one. Every change a worker makes to a running job names the worker (`locked_by`): a worker that
lost its job, for example after a long pause, changes nothing and gets LostJob.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from shared.db.models import DiagnosisJob, DiagnosisJobStep
from shared.db.session import session_scope

ACTIVE = ("queued", "running")


class DailyLimitReached(Exception):
    """The engine of a job has started as many diagnoses today as the daily limit allows. Nothing was added."""

    def __init__(self, engine: str, limit: int):
        super().__init__(f"{engine} has reached its limit of {limit} diagnoses for today")
        self.engine = engine
        self.limit = limit


class LostJob(Exception):
    """This worker no longer owns the job: it was put back in the queue or finished by someone else."""


@dataclass(frozen=True)
class Job:
    """A copy of a job row, safe to use after the session is closed."""

    id: str
    job_key: str
    company_name: str
    domain: str
    competitors: list
    status: str
    step: str | None
    progress_text: str
    progress_percent: int
    attempts: int
    error_reason: str | None
    created_at: datetime
    finished_at: datetime | None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _job(row: DiagnosisJob) -> Job:
    return Job(
        id=row.id, job_key=row.job_key, company_name=row.company_name, domain=row.domain,
        competitors=list(row.competitors or []), status=row.status, step=row.step, progress_text=row.progress_text,
        progress_percent=row.progress_percent, attempts=row.attempts, error_reason=row.error_reason,
        created_at=row.created_at, finished_at=row.finished_at,
    )


def _day_start(now: datetime) -> datetime:
    return now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def enqueue(
    job_key: str, company_name: str, domain: str, competitors: list[dict],
    answer_engine: str = "perplexity", daily_limit: int | None = None,
) -> tuple[Job, bool]:
    """
    Add a job, or return the queued or running job that already has this key. Returns (job, created). The partial
    unique index decides when two requests arrive together: one insert wins, the other reads the winner.

    `daily_limit` is the most jobs of `answer_engine` that may be created per UTC day. Joining a job that already
    exists costs nothing and is always allowed. A new job over the limit raises DailyLimitReached. The count and the
    insert happen under one advisory lock of the engine, so two requests at once cannot both take the last place.
    """
    for _ in range(3):
        with session_scope() as session:
            if daily_limit is not None:
                session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:name))"), {"name": f"daily_limit:{answer_engine}"})
                existing = session.scalars(select(DiagnosisJob).where(DiagnosisJob.job_key == job_key, DiagnosisJob.status.in_(ACTIVE))).first()
                if existing is not None:
                    return _job(existing), False
                started_today = session.scalar(
                    select(func.count()).select_from(DiagnosisJob).where(
                        DiagnosisJob.answer_engine == answer_engine, DiagnosisJob.created_at >= _day_start(_utcnow())
                    )
                )
                if started_today >= daily_limit:
                    raise DailyLimitReached(answer_engine, daily_limit)
            inserted = session.scalars(
                insert(DiagnosisJob)
                .values(
                    id=str(uuid.uuid4()), job_key=job_key, company_name=company_name, domain=domain,
                    competitors=competitors or [], answer_engine=answer_engine, status="queued", progress_text="Waiting for a free spot",
                )
                .on_conflict_do_nothing(index_elements=["job_key"], index_where=DiagnosisJob.status.in_(ACTIVE))
                .returning(DiagnosisJob)
            ).first()
            if inserted is not None:
                return _job(inserted), True
            existing = session.scalars(select(DiagnosisJob).where(DiagnosisJob.job_key == job_key, DiagnosisJob.status.in_(ACTIVE))).first()
            if existing is not None:
                return _job(existing), False
        # The running job finished between the two statements: try again.
    raise RuntimeError("could not add the job")


def get(job_id: str) -> Job | None:
    with session_scope() as session:
        row = session.get(DiagnosisJob, job_id)
        return _job(row) if row else None


def claim_next(worker_id: str, now: datetime | None = None) -> Job | None:
    """Take the oldest job that is due. The row is locked, so another worker skips it."""
    now = now or _utcnow()
    with session_scope() as session:
        row = session.scalars(
            select(DiagnosisJob)
            .where(DiagnosisJob.status == "queued", DiagnosisJob.run_after <= now)
            .order_by(DiagnosisJob.created_at, DiagnosisJob.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        ).first()
        if row is None:
            return None
        row.status, row.locked_by, row.heartbeat_at = "running", worker_id, now
        session.flush()
        return _job(row)


def _owned(session, job_id: str, worker_id: str, **values) -> None:
    result = session.execute(
        update(DiagnosisJob)
        .where(DiagnosisJob.id == job_id, DiagnosisJob.locked_by == worker_id, DiagnosisJob.status == "running")
        .values(**values)
    )
    if result.rowcount != 1:
        raise LostJob(job_id)


def heartbeat(job_id: str, worker_id: str) -> None:
    with session_scope() as session:
        _owned(session, job_id, worker_id, heartbeat_at=_utcnow())


def set_progress(job_id: str, worker_id: str, step: str, text: str, percent: int) -> None:
    """
    Record where the job is. The number never goes down, and it never reaches 100 here: only `finish` does that.
    """
    percent = max(0, min(99, int(percent)))
    with session_scope() as session:
        _owned(
            session, job_id, worker_id, step=step, progress_text=text, heartbeat_at=_utcnow(),
            progress_percent=func.greatest(DiagnosisJob.progress_percent, percent),
        )


def finish(job_id: str, worker_id: str) -> None:
    with session_scope() as session:
        _owned(
            session, job_id, worker_id, status="done", progress_percent=100, progress_text="Your results are ready",
            step="done", locked_by=None, finished_at=_utcnow(), error_reason=None,
        )


def fail(job_id: str, worker_id: str, reason: str) -> None:
    """End the job as failed, with one plain sentence. No retry."""
    with session_scope() as session:
        _owned(session, job_id, worker_id, status="failed", locked_by=None, finished_at=_utcnow(), error_reason=reason)


def retry_later(job_id: str, worker_id: str, delay: timedelta, max_attempts: int, reason: str) -> str:
    """
    A step failed. Count the attempt. Under `max_attempts` the job goes back to the queue after `delay` and keeps
    its stored steps; at the limit it ends as failed with `reason`. Returns the new status.
    """
    with session_scope() as session:
        row = session.scalars(select(DiagnosisJob).where(DiagnosisJob.id == job_id).with_for_update()).first()
        if row is None or row.locked_by != worker_id or row.status != "running":
            raise LostJob(job_id)
        row.attempts += 1
        if row.attempts >= max_attempts:
            row.status, row.locked_by, row.finished_at, row.error_reason = "failed", None, _utcnow(), reason
        else:
            row.status, row.locked_by, row.run_after = "queued", None, _utcnow() + delay
            row.progress_text = "Waiting for a free spot"
        return row.status


def release(job_id: str, worker_id: str) -> None:
    """The worker is stopping on purpose. The job goes back to the queue at once and the attempt is not counted."""
    with session_scope() as session:
        _owned(session, job_id, worker_id, status="queued", locked_by=None, run_after=_utcnow(), progress_text="Waiting for a free spot")


def requeue_stale(timeout: timedelta, max_attempts: int, reason: str, now: datetime | None = None) -> list[str]:
    """
    Running jobs whose heartbeat is older than `timeout` lost their worker. Each goes back to the queue with one
    more attempt; at `max_attempts` it ends as failed. Returns the ids. `SKIP LOCKED` keeps two workers apart.
    """
    now = now or _utcnow()
    changed = []
    with session_scope() as session:
        rows = session.scalars(
            select(DiagnosisJob)
            .where(DiagnosisJob.status == "running", DiagnosisJob.heartbeat_at < now - timeout)
            .with_for_update(skip_locked=True)
        ).all()
        for row in rows:
            row.attempts += 1
            row.locked_by = None
            if row.attempts >= max_attempts:
                row.status, row.finished_at, row.error_reason = "failed", now, reason
            else:
                row.status, row.run_after, row.progress_text = "queued", now, "Waiting for a free spot"
            changed.append(row.id)
    return changed


def save_step(job_id: str, step: str, output: dict) -> None:
    """Store the output of a finished step. Saving the same step again keeps the first output."""
    with session_scope() as session:
        session.execute(
            insert(DiagnosisJobStep).values(job_id=job_id, step=step, output=output)
            .on_conflict_do_nothing(index_elements=["job_id", "step"])
        )


def load_steps(job_id: str) -> dict[str, dict]:
    with session_scope() as session:
        rows = session.scalars(select(DiagnosisJobStep).where(DiagnosisJobStep.job_id == job_id)).all()
        return {row.step: row.output for row in rows}


def queue_stats(now: datetime | None = None) -> dict:
    """How many jobs are queued, how many are running, and how long the oldest queued job has waited in seconds."""
    now = now or _utcnow()
    with session_scope() as session:
        queued, oldest = session.execute(
            select(func.count(), func.min(DiagnosisJob.created_at)).where(DiagnosisJob.status == "queued")
        ).one()
        running = session.scalar(select(func.count()).where(DiagnosisJob.status == "running"))
    return {
        "queued": queued, "running": running,
        "oldest_queued_seconds": None if oldest is None else max(0, int((now - oldest).total_seconds())),
    }
