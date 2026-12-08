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

# A job that waits for a person to approve the questions of a new category is still the one job of its key.
ACTIVE = ("queued", "running", "waiting_review")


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
    category_id: str | None = None
    notify_email: str | None = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _job(row: DiagnosisJob) -> Job:
    return Job(
        id=row.id, job_key=row.job_key, company_name=row.company_name, domain=row.domain,
        competitors=list(row.competitors or []), status=row.status, step=row.step, progress_text=row.progress_text,
        progress_percent=row.progress_percent, attempts=row.attempts, error_reason=row.error_reason,
        created_at=row.created_at, finished_at=row.finished_at, category_id=row.category_id, notify_email=row.notify_email,
    )


def _day_start(now: datetime) -> datetime:
    return now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def enqueue(
    job_key: str, company_name: str, domain: str, competitors: list[dict],
    answer_engine: str = "perplexity", daily_limit: int | None = None, source: str = "free",
) -> tuple[Job, bool]:
    """
    Add a job, or return the queued or running job that already has this key. Returns (job, created). The partial
    unique index decides when two requests arrive together: one insert wins, the other reads the winner.

    `daily_limit` is the most jobs of `answer_engine` that may be created per UTC day. Joining a job that already
    exists costs nothing and is always allowed. A new job over the limit raises DailyLimitReached. The count and the
    insert happen under one advisory lock of the engine, so two requests at once cannot both take the last place.
    `source` is "free" for a visitor and "prospect" for a report the team ordered: it decides which budget the cost counts against.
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
                    competitors=competitors or [], answer_engine=answer_engine, status="queued", progress_text="Waiting for a free spot", source=source,
                )
                # The condition is written out, not sent as parameters: after a few uses of one connection the database
                # keeps a plan for the statement, and it cannot match a parameter to the condition of the index.
                .on_conflict_do_nothing(index_elements=["job_key"], index_where=text("status IN ('queued', 'running', 'waiting_review')"))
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


def hold_for_review(job_id: str, worker_id: str, category_id: str, text: str) -> None:
    """
    The kind of product is new and its questions wait for a person. The job leaves the worker and stays here with its
    stored steps. It costs nothing while it waits. `release_for_category` puts it back in the queue.
    """
    with session_scope() as session:
        _owned(session, job_id, worker_id, status="waiting_review", locked_by=None, category_id=category_id, progress_text=text)


def release_for_category(session, category_id: str) -> list[str]:
    """
    The questions of `category_id` were approved: every job that waited for them goes back in the queue at once. Runs in the
    session of the approval, so the questions and the jobs change together. Returns the ids.
    """
    rows = session.scalars(
        select(DiagnosisJob).where(DiagnosisJob.category_id == category_id, DiagnosisJob.status == "waiting_review").with_for_update()
    ).all()
    for row in rows:
        row.status, row.run_after, row.progress_text = "queued", _utcnow(), "Waiting for a free spot"
    return [row.id for row in rows]


def fail_waiting(session, category_id: str, reason: str) -> list[str]:
    """The questions of `category_id` were thrown away and nothing else is there: the jobs that waited for them end as failed."""
    rows = session.scalars(
        select(DiagnosisJob).where(DiagnosisJob.category_id == category_id, DiagnosisJob.status == "waiting_review").with_for_update()
    ).all()
    for row in rows:
        row.status, row.finished_at, row.error_reason = "failed", _utcnow(), reason
    return [row.id for row in rows]


def count_waiting_categories() -> int:
    """How many new kinds of product have a diagnosis that waits for approval."""
    with session_scope() as session:
        return session.scalar(
            select(func.count(DiagnosisJob.category_id.distinct())).where(DiagnosisJob.status == "waiting_review")
        ) or 0


def set_notify_email(job_id: str, email: str) -> bool:
    """
    Remember where to send the result of a job that waits. Saying it twice with the same address changes nothing. Returns False
    for an unknown job. A different address replaces the old one: the last one the visitor typed is the one that counts.
    """
    with session_scope() as session:
        row = session.get(DiagnosisJob, job_id)
        if row is None:
            return False
        if row.notify_email != email:
            row.notify_email, row.notified_at = email, None
        return True


def pending_notifications() -> list[dict]:
    """Visitors who left an email and whose result is ready but not yet sent. Nothing sends mail yet: this is the list to send from."""
    with session_scope() as session:
        rows = session.scalars(
            select(DiagnosisJob).where(DiagnosisJob.status == "done", DiagnosisJob.notify_email.is_not(None), DiagnosisJob.notified_at.is_(None))
            .order_by(DiagnosisJob.finished_at)
        ).all()
        return [{"job_id": r.id, "email": r.notify_email, "company_name": r.company_name, "domain": r.domain} for r in rows]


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
