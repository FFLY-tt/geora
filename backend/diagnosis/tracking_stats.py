"""
The numbers of paid tracking (docs/08_value_and_measurement.md, sections 3.3 and 3.4).

The mention rate of a round is its mentions divided by its answers. The normal range is a cluster bootstrap by question: the
questions are the unit that is drawn again, and the answers to one question stay together, because the 3 answers to one
question are not independent. The questions are drawn with replacement, as many as there are, RESAMPLES times. The rate of
each draw is its mentions divided by its answers. The 5th and the 95th percentile of those rates are the 90 percent
interval. The random generator has a fixed seed and is made again for each call: the same answers give the same range.
When nothing (or everything) is mentioned every draw is the same, so this interval is 0 to 0 (or all to all). So the Wilson
interval at 90 percent of the same mentions and answers is computed too, and the range shown is the wider of the two: the lower
end is the smaller of the two lows, the upper end the larger of the two highs (decided 2026-12-03).
The rate of one question alone only helps to read the diagnosis and changes a lot (with 3 answers it is 0, 33, 67 or 100).
"""

import math
import random

from diagnosis.engines._stats import wilson_interval

Z_90 = 1.645
RESAMPLES = 2000
INTERVAL_PERCENT = 90
SEED = 20261202

METHOD = {
    "name": "wider_of_cluster_bootstrap_and_wilson",
    "version": "v2",
    "resamples": RESAMPLES,
    "interval_percent": INTERVAL_PERCENT,
    "seed": SEED,
    "unit": "question",
    # The two intervals are both computed. The lower end is the smaller of the two lows and the upper end the larger of the two highs.
    "range": "lower end is the smaller low, upper end is the larger high",
    "wilson_z": Z_90,
}


def _percentile(sorted_values: list[float], fraction: float) -> float:
    position = fraction * (len(sorted_values) - 1)
    below, above = math.floor(position), math.ceil(position)
    return sorted_values[below] + (sorted_values[above] - sorted_values[below]) * (position - below)


def cluster_bootstrap(questions: list[tuple[int, int]]) -> tuple[float, float]:
    """The 90 percent interval of the rate from drawing the questions again. 0 to 0 when no question ever mentions the company."""
    rng = random.Random(SEED)
    rates = []
    for _ in range(RESAMPLES):
        drawn = rng.choices(questions, k=len(questions))
        rates.append(sum(m for m, _ in drawn) / sum(a for _, a in drawn))
    rates.sort()
    tail = (100 - INTERVAL_PERCENT) / 200
    return _percentile(rates, tail), _percentile(rates, 1 - tail)


def summarize(per_question: list[tuple[int, int]]) -> dict | None:
    """
    `per_question` is [(mentions, answers)] for each question that has at least one answer. Returns {mentions, answers, questions,
    rate, low, high} with the rates as fractions between 0 and 1, or None when there is nothing to count. The range is the wider
    of the draw by question and the Wilson interval, so it is never "0 to 0" and never "all to all".
    """
    questions = [(m, a) for m, a in per_question if a > 0]
    if not questions:
        return None
    mentions, answers = sum(m for m, _ in questions), sum(a for _, a in questions)
    boot_low, boot_high = cluster_bootstrap(questions)
    # The questions are not independent, so the draw by question is the honest one. At the edges (nothing or everything is
    # mentioned) it collapses to 0 to 0, so the plain Wilson interval is held next to it and the wider of the two is shown.
    wilson_low, wilson_high = wilson_interval(mentions, answers, Z_90)
    return {
        "mentions": mentions, "answers": answers, "questions": len(questions), "rate": round(mentions / answers, 4),
        "low": round(min(boot_low, wilson_low), 4), "high": round(max(boot_high, wilson_high), 4),
    }


def per_question_rates(per_question: dict[int, tuple[int, int]]) -> list[dict]:
    """The rate of each question, marked as one that changes a lot. Only a help to read the diagnosis."""
    return [
        {"question": index, "mentions": m, "answers": a, "rate": round(m / a, 4) if a else None, "changes_a_lot": True}
        for index, (m, a) in sorted(per_question.items())
    ]


def difference(first: dict, second: dict) -> dict:
    """The difference between the two rounds of a baseline: the wobble that was measured. Rates in points of a percent."""
    return {
        "rate_points": round((first["rate"] - second["rate"]) * 100, 1),
        "mentions": first["mentions"] - second["mentions"],
        "larger_round": 1 if first["rate"] >= second["rate"] else 2,
    }
