"""
The worker process. Start it with `python -m worker` (after `pip install -e backend`, or from the backend folder).

It takes diagnosis jobs from the queue one at a time and runs them (worker/runner.py). When none waits it takes an agent job: planning or writing (worker/agent_runner.py). SIGTERM or SIGINT lets the
step in progress finish, puts the job back in the queue with its stored steps, and exits. Run more than one
worker for more jobs at once: they never take the same job.
"""

import logging
import signal
import sys
import threading

from worker import runner

logger = logging.getLogger("worker")

# How long the loop sleeps between looks at the queue when it is empty.
POLL_SECONDS = 2.0


def run(stop: threading.Event, poll_seconds: float = POLL_SECONDS) -> int:
    """Loop until `stop` is set. Returns the number of rounds it made."""
    return runner.run(stop, poll_seconds)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda _signum, _frame: stop.set())
    run(stop)
    return 0


if __name__ == "__main__":
    sys.exit(main())
