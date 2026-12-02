"""
The numbers of paid tracking (docs/08_value_and_measurement.md, sections 3.3 and 3.4).

The mention rate of a round is its mentions divided by its answers. The normal range is a cluster bootstrap by question: the
questions are the unit that is drawn again, and the answers to one question stay together, because the 3 answers to one
question are not independent. The questions are drawn with replacement, as many as there are, RESAMPLES times. The rate of
each draw is its mentions divided by its answers. The 5th and the 95th percentile of those rates are the 90 percent
interval. The random generator has a fixed seed and is made again for each call: the same answers give the same range.
The rate of one question alone only helps to read the diagnosis and changes a lot (with 3 answers it is 0, 33, 67 or 100).
"""

import math
import random

RESAMPLES = 2000
INTERVAL_PERCENT = 90
SEED = 20261202

METHOD = {
    "name": "cluster_bootstrap_by_question",
    "version": "v1",
    "resamples": RESAMPLES,
    "interval_percent": INTERVAL_PERCENT,
    "seed": SEED,
    "unit": "question",
}


def _percentile(sorted_values: list[float], fraction: float) -> float:
    position = fraction * (len(sorted_values) - 1)
    below, above = math.floor(position), math.ceil(position)
    return sorted_values[below] + (sorted_values[above] - sorted_values[below]) * (position - below)


def summarize(per_question: list[tuple[int, int]]) -> dict | None:
    """
    `per_question` is [(mentions, answers)] for each question that has at least one answer. Returns {mentions, answers, questions,
    rate, low, high} with the rates as fractions between 0 and 1, or None when there is nothing to count. With one question
    there is nothing to draw again, so the range is the rate itself.
    """
    questions = [(m, a) for m, a in per_question if a > 0]
    if not questions:
        return None
    mentions, answers = sum(m for m, _ in questions), sum(a for _, a in questions)
    rng = random.Random(SEED)
    rates = []
    for _ in range(RESAMPLES):
        drawn = rng.choices(questions, k=len(questions))
        rates.append(sum(m for m, _ in drawn) / sum(a for _, a in drawn))
    rates.sort()
    tail = (100 - INTERVAL_PERCENT) / 200
    return {
        "mentions": mentions, "answers": answers, "questions": len(questions), "rate": round(mentions / answers, 4),
        "low": round(_percentile(rates, tail), 4), "high": round(_percentile(rates, 1 - tail), 4),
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
