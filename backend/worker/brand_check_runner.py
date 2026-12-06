"""
What the worker does with the queue of brand checks (shared/db/repositories/brand_checks.py): ask the three questions, compare the
claims with the fact library, judge the tone and store the result. A check that cannot succeed (a refused key, an empty answer) ends
as failed at once with one plain sentence. A failure of a service is tried once more. The result never touches paid tracking.
"""

import logging
import threading
from datetime import timedelta

import requests

from diagnosis import brand_check
from shared import providers
from shared.db.models import Workspace
from shared.db.repositories import brand_checks as checks
from shared.db.session import session_scope

logger = logging.getLogger("worker")

HEARTBEAT_SECONDS = 15.0
STALE_AFTER = timedelta(minutes=5)
MAX_ATTEMPTS = 2
RETRY_DELAY = timedelta(seconds=10)
REASON_TOO_MANY_TRIES = "The brand check could not be finished after several tries. Please try again later."
REASON_PROVIDER = "A service we need refused our request, so the work stopped. Please check the settings."
REASON_NO_WORKSPACE = "We could not find this customer."


class _Heartbeat:
    def __init__(self, check_id: str, worker_id: str, every: float):
        self._check_id, self._worker_id, self._every = check_id, worker_id, every
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=f"brand-heartbeat-{check_id[:8]}", daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc_info):
        self._done.set()
        self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._done.wait(self._every):
            try:
                checks.heartbeat(self._check_id, self._worker_id)
            except checks.LostJob:
                return
            except Exception as error:
                logger.warning("Brand check %s: heartbeat not written (%s)", self._check_id, type(error).__name__)


def process(check: checks.CheckView, worker_id: str, stop: threading.Event, heartbeat_seconds: float = HEARTBEAT_SECONDS, ask=None) -> str:
    """Run one claimed check to its end. Returns done, released, retry, failed or lost."""
    label = f"Brand check {check.id} (workspace {check.workspace_id})"
    try:
        with session_scope() as session:
            row = session.get(Workspace, check.workspace_id)
            brand = row.name if row else ""
        if not brand.strip():
            raise brand_check.CheckFailed(REASON_NO_WORKSPACE)
        with _Heartbeat(check.id, worker_id, heartbeat_seconds):
            found = brand_check.run(check.id, check.workspace_id, brand, stop, ask=ask)
        checks.finish(check.id, worker_id, found["engine"], found["answers"], found["tone"], found["tone_reason"], found["cost_usd"], found["calls"])
        logger.info("%s: done", label)
        return "done"
    except checks.LostJob:
        logger.warning("%s: this worker no longer owns the check", label)
        return "lost"
    except brand_check.Stopping:
        checks.release(check.id, worker_id)
        logger.info("%s: put back in the queue, the worker is stopping", label)
        return "released"
    except brand_check.CheckFailed as error:
        checks.fail(check.id, worker_id, error.reason)
        logger.error("%s: failed, %s", label, error.reason)
        return "failed"
    except providers.ProviderAuthError:
        checks.fail(check.id, worker_id, REASON_PROVIDER)
        return "failed"
    except Exception as error:
        if isinstance(error, requests.RequestException):
            logger.warning("%s: a service failed (%s)", label, type(error).__name__)
        else:
            logger.exception("%s: failed (%s)", label, type(error).__name__)
        try:
            status = checks.retry_later(check.id, worker_id, RETRY_DELAY * (check.attempts + 1), MAX_ATTEMPTS, REASON_TOO_MANY_TRIES)
        except checks.LostJob:
            return "lost"
        return "failed" if status == "failed" else "retry"


def run_once(worker_id: str, stop: threading.Event, heartbeat_seconds: float = HEARTBEAT_SECONDS) -> str | None:
    """Put back checks whose worker is lost, take one check and run it. None when no check is due."""
    for check_id in checks.requeue_stale(STALE_AFTER, MAX_ATTEMPTS, REASON_TOO_MANY_TRIES):
        logger.warning("Brand check %s: no heartbeat, put back in the queue or failed", check_id)
    check = checks.claim_next(worker_id)
    if check is None:
        return None
    logger.info("Brand check %s: taken by %s", check.id, worker_id)
    return process(check, worker_id, stop, heartbeat_seconds)
