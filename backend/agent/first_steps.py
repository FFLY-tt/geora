"""
"What we would do first" on the result page: the top three tasks of the planning rules (agent/planning.py), one sentence each. Plain
rules, no model call and no cost, so the same result always gives the same lines.

Only tasks of a line of work that is open count (planning.line_is_open): a visitor is never told about work we do not do yet.

The lines are read by a marketer on the public result page, so a task whose words break the text rules of the page (a bracket, a slash, a
dash, an internal word, a promise) is left out and the next one takes its place. Fewer than three lines is fine. None means no block.
"""

import logging
import re

from agent import planning
from shared._text_format import find_report_violations
from shared.promise_phrases import UI_PATTERN

logger = logging.getLogger(__name__)

HOW_MANY = 3
# A slash separates things and a spaced hyphen is a dash: neither is allowed in our own words.
_NOT_ALLOWED = re.compile(r"[/]|\s-\s")


def _clean(title: str) -> str | None:
    line = " ".join((title or "").split()).rstrip(".")
    if not line or _NOT_ALLOWED.search(line) or find_report_violations(line) or UI_PATTERN.search(line):
        return None
    return f"{line}."


def first_steps(result: dict, diagnosis_id: str) -> list[str]:
    """Up to three sentences, in the order of the plan. An empty list when the plan has nothing, or cannot be made."""
    try:
        plan = planning.plan_tasks(result, diagnosis_id)
    except Exception:
        logger.exception("Diagnosis %s: the first steps could not be made", diagnosis_id)
        return []
    lines: list[str] = []
    for task in plan.tasks:
        if not planning.line_is_open(task.kind):
            continue
        line = _clean(task.title)
        if line and line not in lines:
            lines.append(line)
        if len(lines) == HOW_MANY:
            break
    return lines
