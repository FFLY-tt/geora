"""
What the worker does with the tracking rounds (shared/db/repositories/tracking.py): take a round, keep its heartbeat, run it, and
decide what happens when it ends. A round that cannot succeed (a refused key, the monthly cap, too many calls) is failed at once.
Any other failure is tried again later, up to MAX_ATTEMPTS, and a retry asks only for the answers that are missing, so nothing is
paid for twice. When the second round of a baseline is done, the baseline is locked.
"""

import logging
import threading
import time
from datetime import timedelta

from diagnosis import tracking_rounds, tracking_schedule, tracking_trend
from shared.config import settings
from shared import providers
from shared.db.repositories import tracking as repo
from worker import watchdog

logger = logging.getLogger("worker")

HEARTBEAT_SECONDS = 15.0
STALE_AFTER = timedelta(minutes=2)
MAX_ATTEMPTS = 3
RETRY_DELAY = timedelta(seconds=10)
REASON_TOO_MANY_TRIES = "The round did not finish after several tries. Please try again later."
REASON_PROVIDER = "A service we need refused our request, so the round stopped. Please check the settings."
REASON_CAP = "This customer has used the monthly limit for calls. The round stopped."


class _Heartbeat:
    def __init__(self, round_id: str, worker_id: str, every: float):
        self._round_id, self._worker_id, self._every = round_id, worker_id, every
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=f"heartbeat-{round_id[:8]}", daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc_info):
        self._done.set()
        self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._done.wait(self._every):
            try:
                repo.heartbeat(self._round_id, self._worker_id)
            except repo.LostRound:
                return
            except Exception as error:
                logger.warning("Round %s: heartbeat not written (%s)", self._round_id, type(error).__name__)


def process(round_row: dict, worker_id: str, stop: threading.Event, heartbeat_seconds: float = HEARTBEAT_SECONDS, ask=None) -> str:
    """Run one claimed round. Returns: done, released, retry, failed or lost."""
    round_id = round_row["id"]
    try:
        with _Heartbeat(round_id, worker_id, heartbeat_seconds):
            summary = watchdog.run_watched(lambda: tracking_rounds.run_round(round_row, stop, ask=ask), round_id, settings.tracking_round_stall_seconds)
        repo.finish(round_id, worker_id, summary)
        logger.info("Round %s: done, %s of %s answers mention the company", round_id, summary["mentions"], summary["answers"])
        if round_row["kind"] == "weekly":
            try:
                tracking_trend.ensure_points(repo.get_set(round_row["set_id"]))
            except Exception:
                logger.exception("Round %s: the trend point could not be made", round_id)
        try:
            if tracking_rounds.lock_baseline_if_ready(round_row["workspace_id"]) is not None:
                # A locked baseline starts the weekly tracking. Asking again changes nothing.
                repo.ensure_schedule(round_row["workspace_id"])
        except Exception:
            logger.exception("Round %s: the baseline could not be locked", round_id)
        return "done"
    except repo.LostRound:
        logger.warning("Round %s: this worker no longer owns the round", round_id)
        return "lost"
    except watchdog.Stalled as stalled:
        logger.error("Round %s: stalled. %s", round_id, stalled)
        try:
            status = repo.retry_later(round_id, worker_id, RETRY_DELAY * (round_row["attempts"] + 1), MAX_ATTEMPTS, REASON_TOO_MANY_TRIES)
        except repo.LostRound:
            return "lost"
        return "failed" if status == "failed" else "retry"
    except tracking_rounds.Stopping:
        repo.release(round_id, worker_id)
        logger.info("Round %s: put back in the queue, the worker is stopping", round_id)
        return "released"
    except tracking_rounds.RoundFailed as error:
        repo.fail(round_id, worker_id, error.reason)
        logger.error("Round %s: failed, %s", round_id, error.reason)
        return "failed"
    except providers.WorkspaceCapExceeded:
        repo.fail(round_id, worker_id, REASON_CAP)
        return "failed"
    except providers.ProviderAuthError:
        repo.fail(round_id, worker_id, REASON_PROVIDER)
        return "failed"
    except Exception as error:
        logger.warning("Round %s: an attempt ended (%s)", round_id, type(error).__name__)
        try:
            status = repo.retry_later(round_id, worker_id, RETRY_DELAY * (round_row["attempts"] + 1), MAX_ATTEMPTS, REASON_TOO_MANY_TRIES)
        except repo.LostRound:
            return "lost"
        return "failed" if status == "failed" else "retry"


SCHEDULE_EVERY_SECONDS = 60.0
_last_schedule_look = float("-inf")


def schedule_due(now_monotonic: float | None = None) -> bool:
    """True when it is time to look at the weekly schedules again. Looking is cheap, but once a minute is enough."""
    global _last_schedule_look
    moment = time.monotonic() if now_monotonic is None else now_monotonic
    if moment - _last_schedule_look < SCHEDULE_EVERY_SECONDS:
        return False
    _last_schedule_look = moment
    return True


def look_at_schedules(now=None) -> int:
    """Make the weekly rounds that are due. Returns how many were made. A problem is logged and never stops the worker."""
    try:
        return len(tracking_schedule.tick(now))
    except Exception:
        logger.exception("The weekly schedules could not be read")
        return 0


def run_once(worker_id: str, stop: threading.Event, heartbeat_seconds: float = HEARTBEAT_SECONDS) -> str | None:
    """Put back rounds whose worker is lost, take one round and run it. Returns its outcome, or None when no round waits."""
    for round_id in repo.requeue_stale(STALE_AFTER, MAX_ATTEMPTS, REASON_TOO_MANY_TRIES):
        logger.warning("Round %s: no heartbeat, put back in the queue or failed", round_id)
    round_row = repo.claim_next(worker_id)
    if round_row is None:
        return None
    logger.info("Round %s: taken by %s", round_row["id"], worker_id)
    return process(round_row, worker_id, stop, heartbeat_seconds)
