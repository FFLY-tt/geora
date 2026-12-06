"""
The watchdog of the workers. A call has a hard time limit (shared/outbound_http.py), so a run should never stand still. This is the
last guard for the case that something still does: a diagnosis or a round that has had no call and no answer finish for longer than
its limit is called stalled. It is given up on and put back in the queue by the runner, with the steps and answers it already has
(so nothing is paid for twice), and the log says what it was waiting for.

The work runs on its own thread. A thread that is truly stuck cannot be killed, so it is left alone (it is a daemon thread and
cannot keep the worker from stopping); anything it still writes is refused because the run has a new owner or is stored by key.
"""

import threading
import time
from typing import Callable

from shared import outbound_http


class Stalled(Exception):
    """The run made no progress for `idle` seconds. The message says what it last did and how many calls were still open."""

    def __init__(self, run_id: str, idle: float, what: str, in_flight: int):
        self.run_id, self.idle, self.what, self.in_flight = run_id, idle, what, in_flight
        super().__init__(
            f"Run {run_id} made no progress for {idle:.1f} seconds. Last thing that finished: {what or 'nothing yet'}. Calls still open: {in_flight}."
        )


def run_watched(work: Callable, run_id: str, stall_seconds: float, poll_seconds: float | None = None, clock: Callable[[], float] = time.monotonic):
    """
    Run `work()` and return what it returns, or raise what it raises. Raises Stalled when nothing finished for `stall_seconds`
    (counted from the start, or from the last thing that finished for `run_id`).
    """
    poll_seconds = poll_seconds if poll_seconds is not None else min(2.0, max(0.05, stall_seconds / 5))
    box: dict = {}
    started = clock()
    outbound_http.touch(run_id, "start")

    def go() -> None:
        try:
            box["result"] = work()
        except BaseException as error:  # noqa: BLE001 - raised again in the caller below
            box["error"] = error

    thread = threading.Thread(target=go, name=f"watched-{run_id[:8]}", daemon=True)
    thread.start()
    try:
        while True:
            thread.join(poll_seconds)
            if not thread.is_alive():
                break
            seen, what, in_flight = outbound_http.last_activity(run_id)
            idle = clock() - max(started, seen if seen is not None else started)
            if idle > stall_seconds:
                raise Stalled(run_id, idle, what, in_flight)
    finally:
        if not thread.is_alive():
            outbound_http.forget(run_id)
    if "error" in box:
        raise box["error"]
    return box.get("result")
