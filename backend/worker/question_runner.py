"""
What the worker does with the queue of question drafts (shared/db/repositories/question_draft_jobs.py): write the 15 questions of a
draft one by one and store them. The page shows how many questions are kept while the job runs. A job that cannot succeed (the
list of competitors is not saved, a draft exists already, someone changed the draft) ends as failed at once with one plain
sentence. A failure of the service is tried once more. The work stops after two minutes by itself and stores the questions that
passed, so a job never runs for long (diagnosis/engines/tiered_questions.py, generate_draft).
"""

import logging
import threading
from datetime import timedelta

import requests

from diagnosis import question_review
from diagnosis.engines import tiered_questions
from shared import providers
from shared.db.repositories import competitor_lists
from shared.db.repositories import question_draft_jobs as jobs
from shared.db.repositories import question_sets as repo

logger = logging.getLogger("worker")

HEARTBEAT_SECONDS = 15.0
STALE_AFTER = timedelta(minutes=3)
MAX_ATTEMPTS = 2
RETRY_DELAY = timedelta(seconds=5)
REASON_TOO_MANY_TRIES = "The questions could not be made after several tries. Please try again later."
REASON_PROVIDER = "A service we need refused our request, so the work stopped. Please check the settings."
REASON_NOTHING = "No question passed the checks. Please try again."
REASON_NOT_REVIEWED = "The list of competitors has not been reviewed yet. Please review it first."
REASON_DRAFT_EXISTS = "This category already has a draft. Approve it or throw it away first."
REASON_NO_DRAFT = "This category has no draft."
REASON_OLD_DRAFT = "Someone changed this draft. Please reload the page and look again."
REASON_NO_CATEGORY = "We could not find this category."


class JobFailed(Exception):
    """The job cannot succeed. `reason` is one plain sentence."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def run_job(job: jobs.DraftJobView, worker_id: str) -> dict:
    def progress(done: int) -> None:
        jobs.set_progress(job.id, worker_id, done)

    try:
        return question_review.make_draft(job.category_id, job.kind, job.revision, job.actor, progress=progress)
    except competitor_lists.NotApproved:
        raise JobFailed(REASON_NOT_REVIEWED) from None
    except repo.DraftExists:
        raise JobFailed(REASON_DRAFT_EXISTS) from None
    except repo.NoDraft:
        raise JobFailed(REASON_NO_DRAFT) from None
    except repo.StaleDraft:
        raise JobFailed(REASON_OLD_DRAFT) from None
    except question_review.NoCategory:
        raise JobFailed(REASON_NO_CATEGORY) from None
    except tiered_questions.NothingMade:
        raise JobFailed(REASON_NOTHING) from None


class _Heartbeat:
    def __init__(self, job_id: str, worker_id: str, every: float):
        self._job_id, self._worker_id, self._every = job_id, worker_id, every
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=f"draft-heartbeat-{job_id[:8]}", daemon=True)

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
                logger.warning("Question draft job %s: heartbeat not written (%s)", self._job_id, type(error).__name__)


def process(job: jobs.DraftJobView, worker_id: str, heartbeat_seconds: float = HEARTBEAT_SECONDS) -> str:
    """Run one claimed job to its end. Returns done, retry, failed or lost."""
    label = f"Question draft job {job.id} (category {job.category_id}, {job.kind})"
    try:
        with _Heartbeat(job.id, worker_id, heartbeat_seconds):
            result = run_job(job, worker_id)
        jobs.finish(job.id, worker_id, result)
        logger.info("%s: done, %s of 15 questions kept", label, result["made"])
        return "done"
    except jobs.LostJob:
        logger.warning("%s: this worker no longer owns the job", label)
        return "lost"
    except JobFailed as error:
        jobs.fail(job.id, worker_id, error.reason)
        logger.error("%s: failed, %s", label, error.reason)
        return "failed"
    except providers.ProviderAuthError:
        jobs.fail(job.id, worker_id, REASON_PROVIDER)
        return "failed"
    except Exception as error:
        logger.exception("%s: failed (%s)", label, type(error).__name__) if not isinstance(error, requests.RequestException) else logger.warning("%s: a service failed (%s)", label, type(error).__name__)
        try:
            status = jobs.retry_later(job.id, worker_id, RETRY_DELAY * (job.attempts + 1), MAX_ATTEMPTS, REASON_TOO_MANY_TRIES)
        except jobs.LostJob:
            return "lost"
        return "failed" if status == "failed" else "retry"


def run_once(worker_id: str, heartbeat_seconds: float = HEARTBEAT_SECONDS) -> str | None:
    """Put back jobs whose worker is lost, take one job and run it. None when no job is due."""
    for job_id in jobs.requeue_stale(STALE_AFTER, MAX_ATTEMPTS, REASON_TOO_MANY_TRIES):
        logger.warning("Question draft job %s: no heartbeat, put back in the queue or failed", job_id)
    job = jobs.claim_next(worker_id)
    if job is None:
        return None
    logger.info("Question draft job %s: taken by %s", job.id, worker_id)
    return process(job, worker_id, heartbeat_seconds)
