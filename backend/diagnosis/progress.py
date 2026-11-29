"""
Progress of a diagnosis, as a whole number from 0 to 100, and the plain words shown next to it.

The weights come from one real run (see the comment at the weights). They are to be checked again with more runs. Each step owns a part of the bar and moves
inside it as its own work gets done: answering moves with the answers that came back, reading pages moves with
the pages read, the check of the website moves with the checks that finished. The bar never reaches 100 while a
job runs. Only a saved result does that (shared.db.repositories.jobs.finish).
"""

import contextvars
from contextlib import contextmanager
from typing import Callable

# (start, end) in percent. The last step to 99, so that 100 means the result is saved.
# Measured 2026-11-29: one diagnosis of feroot.com with Gemini on Vertex AI took 131 seconds. Answering the 15 questions
# took about 105 s (80 percent, and one slow call of 61 s is in it), reading the cited pages about 6 s, checking the
# website about 10 s, putting the result together about 8 s. One sample, one engine: the share of the answers will
# differ with Perplexity. Check again with more runs.
ANSWERS = (0, 78)
CITED_PAGES = (78, 86)
OWN_SITE = (86, 99)

STEP_RANGES = {"answers": ANSWERS, "cited_pages": CITED_PAGES, "own_site": OWN_SITE}
STEP_TEXT = {
    "answers": "Asking AI the questions your customers ask",
    "cited_pages": "Reading the pages AI used",
    "own_site": "Checking your website",
    "saving": "Putting your results together",
}
CACHE_HIT_PERCENT = 100


def percent(step: str, done: int, total: int) -> int:
    """The percent for `done` of `total` units finished inside `step`. Never outside the step's own range."""
    start, end = STEP_RANGES[step]
    if total <= 0:
        return start
    share = min(max(done, 0), total) / total
    return start + int((end - start) * share)


# The engines call report(done, total) when a unit of work finishes. The job sets what receives it.
_reporter: contextvars.ContextVar[Callable[[int, int], None] | None] = contextvars.ContextVar("progress_reporter", default=None)


def report(done: int, total: int) -> None:
    """Tell the running job how far the current step is. Does nothing when nobody listens, and never raises."""
    receiver = _reporter.get()
    if receiver is not None:
        try:
            receiver(done, total)
        except Exception:
            pass


@contextmanager
def reporting(receiver: Callable[[int, int], None]):
    """Inside the block, report() calls `receiver(done, total)`."""
    token = _reporter.set(receiver)
    try:
        yield
    finally:
        _reporter.reset(token)
