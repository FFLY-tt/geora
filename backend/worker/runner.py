"""
What the worker does with the queue: take a job, keep its heartbeat alive while it runs, and decide what happens
when it ends (done, try again, failed, or put back because the worker is stopping).
"""

import logging
import threading
import uuid
from datetime import timedelta

from diagnosis import pipeline
from diagnosis.engines.citation_engine import NewCategoryWaiting
from shared import providers
from shared.db import DatabaseUnavailable
from shared.db.repositories import jobs
from shared.config import settings
from worker import agent_runner, brand_check_runner, question_runner, tracking_runner, watchdog

logger = logging.getLogger("worker")

HEARTBEAT_SECONDS = 15.0
# A running job with no heartbeat for this long lost its worker and goes back to the queue.
STALE_AFTER = timedelta(minutes=2)
# After this many tries a job ends as failed. Attempts are counted when a step fails and when a worker is lost.
MAX_ATTEMPTS = 3
# Wait before the next try, times the number of tries so far.
RETRY_DELAY = timedelta(seconds=10)


def new_worker_id() -> str:
    return f"worker-{uuid.uuid4().hex[:8]}"


class _Heartbeat:
    """Touches the job every few seconds on its own thread, so a long step does not look like a dead worker."""

    def __init__(self, job_id: str, worker_id: str, every: float):
        self._job_id, self._worker_id, self._every = job_id, worker_id, every
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=f"heartbeat-{job_id[:8]}", daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc_info):
        self._done.set()
        self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._done.wait(self._every):
            try:
                jobs.heartbeat(self._job_id, self._worker_id)
            except jobs.LostJob:
                return
            except Exception as error:
                logger.warning("Diagnosis %s: heartbeat not written (%s)", self._job_id, type(error).__name__)


def process(job: jobs.Job, worker_id: str, stop: threading.Event, heartbeat_seconds: float = HEARTBEAT_SECONDS) -> str:
    """
    Run one claimed job to its end. Returns what happened: done, released, waiting, retry, failed or lost.
    A job that cannot succeed (a refused key, too few answers) is failed at once and never tried again.
    """
    try:
        with _Heartbeat(job.id, worker_id, heartbeat_seconds):
            watchdog.run_watched(lambda: pipeline.run(job, worker_id, stop), job.id, settings.diagnosis_stall_seconds)
        return "done"
    except jobs.LostJob:
        logger.warning("Diagnosis %s: this worker no longer owns the job", job.id)
        return "lost"
    except watchdog.Stalled as stalled:
        logger.error("Diagnosis %s: stalled. %s", job.id, stalled)
        try:
            status = jobs.retry_later(job.id, worker_id, RETRY_DELAY * (job.attempts + 1), MAX_ATTEMPTS, pipeline.REASON_TOO_MANY_TRIES)
        except jobs.LostJob:
            return "lost"
        return "failed" if status == "failed" else "retry"
    except pipeline.Stopping:
        jobs.release(job.id, worker_id)
        logger.info("Diagnosis %s: put back in the queue, the worker is stopping", job.id)
        return "released"
    except NewCategoryWaiting as waiting:
        # A new kind of product: its questions are a draft for a person to approve. The job waits and costs nothing.
        jobs.hold_for_review(job.id, worker_id, waiting.category_id, pipeline.REASON_WAITING_FOR_REVIEW)
        logger.info("Diagnosis %s: waiting for the questions of category %s to be approved", job.id, waiting.category_id)
        return "waiting"
    except pipeline.JobFailed as error:
        jobs.fail(job.id, worker_id, error.reason)
        logger.error("Diagnosis %s: failed, %s", job.id, error.reason)
        return "failed"
    except providers.ProviderAuthError:
        jobs.fail(job.id, worker_id, pipeline.REASON_SERVICE_REFUSED)
        return "failed"
    except Exception as error:
        logger.exception("Diagnosis %s: a step failed (%s)", job.id, type(error).__name__)
        try:
            status = jobs.retry_later(job.id, worker_id, RETRY_DELAY * (job.attempts + 1), MAX_ATTEMPTS, pipeline.REASON_TOO_MANY_TRIES)
        except jobs.LostJob:
            return "lost"
        logger.info("Diagnosis %s: attempt %s of %s ended, job is now %s", job.id, job.attempts + 1, MAX_ATTEMPTS, status)
        return "failed" if status == "failed" else "retry"


def run_once(worker_id: str, stop: threading.Event, heartbeat_seconds: float = HEARTBEAT_SECONDS) -> str | None:
    """Put back jobs whose worker is lost, take one job and run it. Returns its outcome, or None when the queue is empty."""
    for job_id in jobs.requeue_stale(STALE_AFTER, MAX_ATTEMPTS, pipeline.REASON_TOO_MANY_TRIES):
        logger.warning("Diagnosis %s: no heartbeat, put back in the queue or failed", job_id)
    job = jobs.claim_next(worker_id)
    if job is None:
        # No diagnosis waits: look at the agent queue (planning and writing).
        outcome = agent_runner.run_once(worker_id, heartbeat_seconds)
        # Then the drafts of question sets, then the rounds of paid tracking.
        if outcome is None:
            outcome = question_runner.run_once(worker_id, heartbeat_seconds)
        if outcome is None:
            outcome = brand_check_runner.run_once(worker_id, stop, heartbeat_seconds)
        return outcome if outcome is not None else tracking_runner.run_once(worker_id, stop, heartbeat_seconds)
    logger.info("Diagnosis %s: taken by %s", job.id, worker_id)
    return process(job, worker_id, stop, heartbeat_seconds)


def run(stop: threading.Event, poll_seconds: float, worker_id: str | None = None) -> int:
    """Work through the queue until `stop` is set. A job in progress is finished first. Returns the number of rounds."""
    worker_id = worker_id or new_worker_id()
    rounds = 0
    logger.info("Worker %s started", worker_id)
    while not stop.is_set():
        rounds += 1
        outcome = None
        try:
            if tracking_runner.schedule_due():
                tracking_runner.look_at_schedules()
            outcome = run_once(worker_id, stop)
        except DatabaseUnavailable as error:
            logger.error("Worker %s: the database is not available (%s)", worker_id, error.reason)
        except Exception:
            logger.exception("Worker %s: the round failed", worker_id)
        # With work waiting, look again at once. With none, or a problem, wait.
        if outcome is None:
            stop.wait(poll_seconds)
    logger.info("Worker %s stopped after %s rounds", worker_id, rounds)
    return rounds
