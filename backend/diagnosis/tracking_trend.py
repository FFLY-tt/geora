"""
The trend of weekly tracking and the verdict "beyond normal wobble" (docs/08_value_and_measurement.md, sections 3.4 and 3.5).

For each weekly round of a question set, the rolling rate is the mention rate over the last WINDOW finished rounds of the set (fewer
when fewer exist), counted per question and then drawn again by question (diagnosis/tracking_stats.py), so the normal range is the
same wider-of-two range as everywhere else.

The verdict compares the rolling rate with the baseline rate. The difference "rolling minus baseline" gets a 95 percent interval from
a paired cluster bootstrap: the questions are drawn again with replacement, the same draw is used for the rolling counts and the
baseline counts, and the difference is taken in every draw. The 2.5th and 97.5th percentile of the differences are the interval.
- the whole interval above 0: "Up, beyond normal wobble"
- the whole interval below 0: "Down, beyond normal wobble"
- otherwise (an end of the interval on 0 counts as crossing it): "Within normal wobble"
It is computed three times: all questions, the same 15 questions as the free check, and the 15 questions of the customer.

Two report states, decided by the baseline: under TRACKING_NOT_MENTIONED_BELOW (5 percent by default) the state is "not yet
mentioned" and a question that is mentioned for the first time is a milestone in two steps: "First seen, watching", then "Seen
again" when it is mentioned at least once more in the next two rounds. At or above the threshold the state is "mentioned" and the
trend leads.

The points are stored in the summary of their round, once, so a page that reads a year of weeks does not draw anything again.
"""

import random

from diagnosis import tracking_stats
from shared.config import settings
from shared.db.repositories import tracking as repo

# The interval of the verdict is 95 percent (decided 2026-12-04): a customer is told that an effect is beyond normal wobble only when it
# is clear, so the verdict errs towards "within". The normal range drawn on the chart stays at 90 percent.
COMPARE_INTERVAL_PERCENT = 95
VERDICT_UP = "Up, beyond normal wobble"
VERDICT_DOWN = "Down, beyond normal wobble"
VERDICT_WITHIN = "Within normal wobble"
STATE_NOT_YET = "not_yet_mentioned"
STATE_MENTIONED = "mentioned"
MILESTONE_FIRST = "First seen, watching"
MILESTONE_AGAIN = "Seen again"
MILESTONE_ONCE = "Seen once only"
# After a first mention the next two rounds are watched.
WATCH_ROUNDS = 2
GROUP_ORIGIN = {"all": None, "free_check": "category", "customer": "customer"}


def _counts(rows: list[dict]) -> dict[int, tuple[int, int]]:
    return {row["question"]: (row["mentions"], row["answers"]) for row in rows}


def _add(parts: list[dict[int, tuple[int, int]]]) -> dict[int, tuple[int, int]]:
    total: dict[int, tuple[int, int]] = {}
    for part in parts:
        for question, (m, a) in part.items():
            old_m, old_a = total.get(question, (0, 0))
            total[question] = (old_m + m, old_a + a)
    return total


def _of_group(counts: dict[int, tuple[int, int]], origins: dict[int, str], group: str) -> list[tuple[int, int]]:
    wanted = GROUP_ORIGIN[group]
    return [v for q, v in sorted(counts.items()) if wanted is None or origins.get(q) == wanted]


def compare(rolling: list[tuple[int, int]], base: list[tuple[int, int]]) -> dict | None:
    """
    `rolling` and `base` are [(mentions, answers)] in the same order of questions (a question that was not asked is (0, 0) in one of
    them and is left out of the draw only when it is (0, 0) in both). Returns {rolling_rate, baseline_rate, difference, low, high,
    verdict} with the rates as fractions, or None when one side has no answers.
    """
    pairs = [(r, b) for r, b in zip(rolling, base) if r[1] > 0 and b[1] > 0]
    if not pairs:
        return None
    roll_m, roll_a = sum(r[0] for r, _ in pairs), sum(r[1] for r, _ in pairs)
    base_m, base_a = sum(b[0] for _, b in pairs), sum(b[1] for _, b in pairs)
    rng = random.Random(tracking_stats.SEED)
    differences = []
    for _ in range(tracking_stats.RESAMPLES):
        drawn = rng.choices(pairs, k=len(pairs))
        differences.append(sum(r[0] for r, _ in drawn) / sum(r[1] for r, _ in drawn) - sum(b[0] for _, b in drawn) / sum(b[1] for _, b in drawn))
    differences.sort()
    tail = (100 - COMPARE_INTERVAL_PERCENT) / 200
    low, high = tracking_stats._percentile(differences, tail), tracking_stats._percentile(differences, 1 - tail)
    verdict = VERDICT_UP if low > 0 else VERDICT_DOWN if high < 0 else VERDICT_WITHIN
    return {
        "rolling_rate": round(roll_m / roll_a, 4), "baseline_rate": round(base_m / base_a, 4), "difference": round(roll_m / roll_a - base_m / base_a, 4),
        "low": round(low, 4), "high": round(high, 4), "verdict": verdict,
    }


def verdict_of(low: float, high: float) -> str:
    return VERDICT_UP if low > 0 else VERDICT_DOWN if high < 0 else VERDICT_WITHIN


def point(rounds: list[dict], index: int, base_counts: dict[int, tuple[int, int]] | None, origins: dict[int, str]) -> dict:
    """The trend point of rounds[index] (done weekly rounds of one set in order): the rolling rate and range, and the verdicts."""
    window = rounds[max(0, index - settings.tracking_trend_window + 1) : index + 1]
    counts = _add([_counts(r["summary"].get("per_question") or []) for r in window])
    out = {"rounds_in_window": len(window), "groups": {}, "compared": base_counts is not None}
    for group in GROUP_ORIGIN:
        rolling = _of_group(counts, origins, group)
        found = tracking_stats.summarize(rolling)
        entry = {"rolling": found}
        if base_counts is not None and found is not None:
            keys = [q for q in sorted(set(counts) | set(base_counts)) if GROUP_ORIGIN[group] is None or origins.get(q) == GROUP_ORIGIN[group]]
            entry["comparison"] = compare([counts.get(q, (0, 0)) for q in keys], [base_counts.get(q, (0, 0)) for q in keys])
        out["groups"][group] = entry
    return out


def origins_of(tracking_set: dict) -> dict[int, str]:
    return {i: q.get("origin") for i, q in enumerate(tracking_set["questions"])}


def base_counts_of(baseline: dict | None) -> dict[int, tuple[int, int]] | None:
    return None if baseline is None else _counts(baseline["summary"].get("per_question") or [])


def ensure_points(tracking_set: dict) -> list[dict]:
    """
    The done weekly rounds of a set in order, each with its trend point stored in its summary. A point is made once. A point made
    before the baseline of the set existed (a new set that runs next to the old one) is made again when the baseline is there.
    """
    baseline = repo.get_baseline(tracking_set["id"])
    base = base_counts_of(baseline)
    origins = origins_of(tracking_set)
    rounds = sorted((r for r in repo.list_rounds(tracking_set["id"]) if r["kind"] == "weekly" and r["status"] == "done"), key=lambda r: r["seq"])
    for index, row in enumerate(rounds):
        have = row["summary"].get("trend")
        if have is not None and (have["compared"] or base is None):
            continue
        made = point(rounds, index, base, origins)
        repo.add_to_summary(row["id"], "trend", made)
        row["summary"]["trend"] = made
    return rounds


def milestones(tracking_set: dict, baseline: dict | None, rounds: list[dict]) -> list[dict]:
    """
    The first mention of each question, in two steps. A question counts as first seen when the baseline never mentioned it and a weekly
    round does. It is "Seen again" when one of the next two rounds mentions it too; when two rounds pass without it, "Seen once only".
    """
    base = base_counts_of(baseline) or {}
    per_round = [{row["question"]: row["mentions"] for row in r["summary"].get("per_question") or []} for r in rounds]
    found = []
    first_at: dict[int, int] = {}
    for index, mentions in enumerate(per_round):
        for question, count in mentions.items():
            if count > 0 and question not in first_at and base.get(question, (0, 0))[0] == 0:
                first_at[question] = index
    for question, index in sorted(first_at.items(), key=lambda kv: (kv[1], kv[0])):
        later = per_round[index + 1 : index + 1 + WATCH_ROUNDS]
        again = next((i for i, m in enumerate(later) if m.get(question, 0) > 0), None)
        status = MILESTONE_AGAIN if again is not None else MILESTONE_FIRST if len(later) < WATCH_ROUNDS else MILESTONE_ONCE
        found.append({
            "question": question, "text": tracking_set["questions"][question]["text"], "status": status, "first_round": rounds[index]["seq"],
            "first_at": rounds[index]["finished_at"], "again_round": None if again is None else rounds[index + 1 + again]["seq"],
        })
    return found


def state_of(baseline: dict | None) -> str | None:
    """Not yet mentioned when the baseline rate is under the threshold, else mentioned. None without a baseline."""
    if baseline is None:
        return None
    return STATE_NOT_YET if baseline["summary"]["combined"]["rate"] < settings.tracking_not_mentioned_below else STATE_MENTIONED


def view(workspace_id: int) -> dict | None:
    """
    All the trend of a workspace for the page: the sets in order of their questions, each with its baseline, its points and, for the
    newest set, the verdicts and the milestones. The chart is one line: each set owns the time from its approval to the approval of
    the next one, so a change of questions is a mark on the line and the old and new rounds of the parallel weeks are not drawn twice.
    """
    sets = repo.list_sets(workspace_id, ("active", "previous", "retired"))
    sets = [s for s in sets if repo.get_baseline(s["id"]) is not None or s["status"] == "active"]
    if not sets:
        return None
    series, changes = [], []
    for position, tracking_set in enumerate(sets):
        start = tracking_set["details"].get("approved_at") or tracking_set["created_at"]
        end = sets[position + 1]["details"].get("approved_at") if position + 1 < len(sets) else None
        rounds = ensure_points(tracking_set)
        baseline = repo.get_baseline(tracking_set["id"])
        if position > 0:
            changes.append({"at": start, "set_version": tracking_set["version"]})
        for row in rounds:
            if row["finished_at"] < start or (end is not None and row["finished_at"] >= end):
                continue
            allp = row["summary"]["trend"]["groups"]["all"]
            rolling = allp["rolling"]
            series.append({
                "round_id": row["id"], "seq": row["seq"], "set_version": tracking_set["version"], "finished_at": row["finished_at"],
                "rate": row["summary"].get("rate"), "rolling": rolling, "rounds_in_window": row["summary"]["trend"]["rounds_in_window"],
                "baseline_rate": None if baseline is None else baseline["summary"]["combined"]["rate"],
                "baseline_low": None if baseline is None else baseline["summary"]["combined"]["low"],
                "baseline_high": None if baseline is None else baseline["summary"]["combined"]["high"],
                "model_changed": bool(row["summary"].get("model_changed")),
            })
    current = sets[-1]
    baseline = repo.get_baseline(current["id"])
    rounds = ensure_points(current)
    latest = rounds[-1] if rounds else None
    state = state_of(baseline)
    return {
        "state": state, "threshold": settings.tracking_not_mentioned_below, "window": settings.tracking_trend_window, "series": series,
        "set_changes": changes, "set_version": current["version"], "waiting_for_baseline": baseline is None,
        "latest": None if latest is None else {"seq": latest["seq"], "finished_at": latest["finished_at"], "groups": latest["summary"]["trend"]["groups"], "rounds_in_window": latest["summary"]["trend"]["rounds_in_window"]},
        "baseline_difference": None if baseline is None else baseline["summary"].get("difference"),
        "milestones": milestones(current, baseline, rounds) if state == STATE_NOT_YET else [],
        "per_question": [] if latest is None else _rolling_per_question(latest, rounds, settings.tracking_trend_window),
    }


def _rolling_per_question(latest: dict, rounds: list[dict], window: int) -> list[dict]:
    last = rounds[-window:]
    counts = _add([_counts(r["summary"].get("per_question") or []) for r in last])
    return [{"question": q, "mentions": m, "answers": a, "rate": round(m / a, 4) if a else None, "changes_a_lot": True} for q, (m, a) in sorted(counts.items())]
