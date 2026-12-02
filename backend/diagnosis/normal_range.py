"""
The normal range of the mention count on the free result: "Normal range: A to B of N."

Method, first version (docs/08_value_and_measurement.md, section 3.6): a bootstrap by question. The mentions and the
answers of one question stay together. RESAMPLES times, the questions are drawn with replacement, as many as there
are, and the mention rate of the draw is its mentions divided by its answers. The 5th and the 95th percentile of the
rates are the 90 percent interval. They are multiplied by the number of answers and rounded to whole counts.

The random generator has a fixed seed and is made again for each call, so the same answers always give the same range.
The first version is to be calibrated later with the real wobble of the two baseline rounds.
"""

import math
import random

METHOD = {
    "name": "bootstrap_by_question",
    "version": "v1",
    "resamples": 2000,
    "interval_percent": 90,
    "seed": 20261201,
    "calibration": "First version. To be calibrated with the real wobble measured by two baseline rounds.",
}


def _percentile(sorted_values: list[float], fraction: float) -> float:
    """The percentile with linear steps between the two nearest values."""
    position = fraction * (len(sorted_values) - 1)
    below = math.floor(position)
    above = math.ceil(position)
    return sorted_values[below] + (sorted_values[above] - sorted_values[below]) * (position - below)


def _whole(value: float) -> int:
    """Round half up, so the same number always gives the same count on every machine."""
    return int(math.floor(value + 0.5 + 1e-9))


def _per_question(per_query_results: list[dict]) -> list[tuple[int, int]]:
    """[(mentions, answers)] for each question that has at least one answer."""
    found = []
    for entry in per_query_results or []:
        runs = [run for run in entry.get("runs") or [] if run.get("status") == "ok"]
        if runs:
            found.append((sum(1 for run in runs if run.get("is_hit")), len(runs)))
    return found


def compute(per_query_results: list[dict]) -> dict | None:
    """
    {low, high, total} for the answers behind a mention count, or None when fewer than two questions have an answer
    (nothing to resample). `low` and `high` are whole counts out of `total` answers.
    """
    questions = _per_question(per_query_results)
    if len(questions) < 2:
        return None
    total = sum(answers for _, answers in questions)
    rng = random.Random(METHOD["seed"])
    rates = []
    for _ in range(METHOD["resamples"]):
        drawn = rng.choices(questions, k=len(questions))
        answers = sum(a for _, a in drawn)
        rates.append(sum(m for m, _ in drawn) / answers)
    rates.sort()
    tail = (100 - METHOD["interval_percent"]) / 200
    low = max(0, _whole(_percentile(rates, tail) * total))
    high = min(total, _whole(_percentile(rates, 1 - tail) * total))
    return {"low": low, "high": high, "total": total}


def for_citation(citation: dict | None) -> dict | None:
    """The normal range of a citation_visibility dimension (as a dict), or None when it has no answers to count."""
    details = (citation or {}).get("details") or {}
    if (citation or {}).get("score") == -1 or details.get("status") == "insufficient_data":
        return None
    return compute(details.get("per_query_results"))
