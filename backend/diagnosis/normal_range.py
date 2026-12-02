"""
The normal range of the mention count on the free result: "Normal range: A to B of N."

Method, version v2 (docs/08_value_and_measurement.md, section 3.6): the Wilson score interval at 90 percent (z = 1.645) of the
mentions out of the answers, multiplied by the number of answers and rounded to whole counts. The free diagnosis asks each
question once, so a draw by question is the same as a plain draw, and it gives "0 to 0" at the edges, which misleads. The Wilson
interval stays sensible there: 0 of 15 gives 0 to 2. The bootstrap by question is for paid tracking, where each question is
asked three times (diagnosis/tracking_stats.py).

It uses only the stored answers and no random numbers, so the same answers always give the same range, and a result saved
with an older method gets the new range when it is read. The first version is to be calibrated later with the real wobble of
the two baseline rounds.
"""

import math

from diagnosis.engines._stats import wilson_interval

Z_90 = 1.645

METHOD = {
    "name": "wilson_interval",
    "version": "v2",
    "interval_percent": 90,
    "z": Z_90,
    "calibration": "First version. To be calibrated with the real wobble measured by two baseline rounds.",
}


def _whole(value: float) -> int:
    """Round half up, so the same number always gives the same count on every machine."""
    return int(math.floor(value + 0.5 + 1e-9))


def _counts(per_query_results: list[dict]) -> tuple[int, int]:
    """(mentions, answers) over the answers that came back."""
    mentions = answers = 0
    for entry in per_query_results or []:
        for run in entry.get("runs") or []:
            if run.get("status") == "ok":
                answers += 1
                mentions += 1 if run.get("is_hit") else 0
    return mentions, answers


def compute(per_query_results: list[dict]) -> dict | None:
    """{low, high, total}: whole counts out of `total` answers, or None when no answer came back."""
    mentions, total = _counts(per_query_results)
    interval = wilson_interval(mentions, total, Z_90)
    if interval is None:
        return None
    low = max(0, _whole(interval[0] * total))
    high = min(total, _whole(interval[1] * total))
    return {"low": low, "high": high, "total": total}


def for_citation(citation: dict | None) -> dict | None:
    """The normal range of a citation_visibility dimension (as a dict), or None when it has no answers to count."""
    details = (citation or {}).get("details") or {}
    if (citation or {}).get("score") == -1 or details.get("status") == "insufficient_data":
        return None
    return compute(details.get("per_query_results"))
