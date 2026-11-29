"""
The worker process. Start it with `python -m worker` (after `pip install -e backend`, or from the backend folder).

For now it only starts, waits and stops cleanly when it receives SIGINT or SIGTERM. The job queue it will work
through is built in T1.5.
"""

import logging
import signal
import sys
import threading

logger = logging.getLogger("worker")

# How long the loop sleeps between looks at the queue. The queue does not exist yet.
POLL_SECONDS = 2.0


def run(stop: threading.Event, poll_seconds: float = POLL_SECONDS) -> int:
    """Loop until `stop` is set. Returns the number of rounds it made."""
    rounds = 0
    logger.info("Worker started")
    while not stop.is_set():
        rounds += 1
        # T1.5: take one job from the queue here.
        stop.wait(poll_seconds)
    logger.info("Worker stopped after %s rounds", rounds)
    return rounds


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda _signum, _frame: stop.set())
    run(stop)
    return 0


if __name__ == "__main__":
    sys.exit(main())
