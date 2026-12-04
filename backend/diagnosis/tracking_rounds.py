"""
One round of paid tracking and the baseline (docs/08_value_and_measurement.md, sections 3.2 and 3.3).

A round asks every question of the workspace's tracking set SAMPLES times: 30 questions, 90 answers. Each answer is a new call to
the same engine; nothing is shared or cached between the three, and each answer is stored with the model name and version the
provider sent back. The answers are stored one by one, so a round that starts again (a crash, a retry) asks only for what is
missing. The calls are counted in api_call_log under the workspace and the round id.

The baseline is two rounds of the same set, on the same engine, at least TRACKING_BASELINE_GAP_DAYS apart. When both are done they
are joined and locked once. Their difference is stored as the normal wobble that was measured.
"""

import logging
import math
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

from diagnosis import tracking_stats
from diagnosis.engines import citation_engine as engine
from shared import outbound_http, providers
from shared.config import settings
from shared.db.repositories import api_calls
from shared.db.repositories import tracking as repo

logger = logging.getLogger(__name__)

SAMPLES = 3
CONCURRENCY = 4
# The most calls one round may make: 30 questions times 3, and a little room. A round never asks for more than this.
MAX_CALLS_PER_ROUND = 100


class Stopping(Exception):
    """The worker was asked to stop. The round goes back to the queue with its stored answers."""


class RoundFailed(Exception):
    """The round cannot succeed and must not be tried again. `reason` is one plain sentence."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class RoundIncomplete(Exception):
    """Too few answers came back this time. The round is tried again for the missing ones."""


class NotYet(Exception):
    """The next step cannot start yet. The message is one plain sentence that is safe to show."""


def askable(tracking_set: dict) -> list[int]:
    """The questions that are asked: every question that is not marked as skipped."""
    return [i for i, q in enumerate(tracking_set["questions"]) if not q.get("skipped") and q["text"].strip()]


def _ask_one(query: str, company: dict, category: str) -> dict:
    return engine._execute_single_run(query, company["domain"], company["company_name"], category, engine._is_common_word_company_name(company["company_name"]))


def run_round(round_row: dict, stop: threading.Event, ask=None) -> dict:
    """
    Ask what is missing, then summarize the round. Returns the summary to store. Raises Stopping, RoundFailed or RoundIncomplete.
    `ask(query, company, category)` can be replaced in tests; it returns what citation_engine._execute_single_run returns.
    """
    from diagnosis import tracking_questions  # here and not at the top: it imports the question review

    ask = ask or _ask_one
    tracking_set = repo.get_set(round_row["set_id"])
    workspace_id = round_row["workspace_id"]
    company = tracking_questions.workspace_company(workspace_id)
    category = tracking_set["category_id"]
    indexes = askable(tracking_set)
    stored = {(a["question_index"], a["sample"]) for a in repo.answers_of(round_row["id"])}
    todo = [(i, s) for i in indexes for s in range(1, SAMPLES + 1) if (i, s) not in stored]
    if len(todo) > MAX_CALLS_PER_ROUND:
        raise RoundFailed("This round would make more calls than one round may make.")
    outbound_http.set_run_id(round_row["id"])
    logger.info("Round %s: started for workspace %s, %d answers stored, %d to ask", round_row["id"], workspace_id, len(stored), len(todo))

    def one(index: int, sample: int) -> bool:
        if stop.is_set():
            return False
        result = ask(tracking_set["questions"][index]["text"], company, category)
        if result.get("status") != "ok":
            return False
        outbound_http.touch(round_row["id"], "answer stored")
        repo.add_answer(
            round_row["id"], index, sample, answer_text=result.get("answer_text", ""), citations=list(result.get("all_citations") or []),
            is_hit=result.get("is_hit"), classification=result.get("mention_classification") or "", model_version=result.get("model_version") or "",
        )
        return True

    with providers.workspace_scope(workspace_id), ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        futures = [executor.submit(outbound_http.run_in_context(one), i, s) for i, s in todo]
        asked = 0
        for future in as_completed(futures):
            asked += 1 if future.result() else 0
    refused = providers.take_auth_failure(round_row["id"])
    if refused is not None:
        raise refused
    if stop.is_set():
        raise Stopping()

    answers = repo.answers_of(round_row["id"])
    expected = len(indexes) * SAMPLES
    needed = math.ceil(settings.tracking_min_answer_share * expected)
    if len(answers) < needed:
        logger.warning("Round %s: %d of %d answers, at least %d needed", round_row["id"], len(answers), expected, needed)
        raise RoundIncomplete(f"{len(answers)} of {expected} answers")
    return summarize_round(round_row, tracking_set, answers, expected)


def _per_question(answers: list[dict]) -> dict[int, tuple[int, int]]:
    """{question: (mentions, answers)} over the answers that could be classified."""
    found: dict[int, tuple[int, int]] = {}
    for answer in answers:
        if answer["is_hit"] is None:
            continue
        mentions, total = found.get(answer["question_index"], (0, 0))
        found[answer["question_index"]] = (mentions + (1 if answer["is_hit"] else 0), total + 1)
    return found


def _model_check(tracking_set: dict, models: list[str]) -> dict:
    """
    {"model_changed": True} when the provider returned a model version that the baseline did not have. The round still counts: it is
    only marked. A set without a baseline (the rounds of the baseline itself, a new set that waits for its own) is not checked.
    """
    baseline = repo.get_baseline(tracking_set["id"])
    if baseline is None or not models:
        return {}
    known = {m for versions in baseline["meta"].get("model_versions", {}).values() for m in versions}
    if not known or set(models) <= known:
        return {}
    return {"model_changed": True, "baseline_model_versions": sorted(known)}


# The two groups that are shown next to the whole round. The first 15 questions of a set are the questions of the free check, word
# for word, so the rate of this group is measured with the same yardstick as the free page.
GROUPS = {"free_check": "category", "customer": "customer"}


def _groups(per_question: dict[int, tuple[int, int]], tracking_set: dict) -> dict:
    origin = {index: question.get("origin") for index, question in enumerate(tracking_set["questions"])}
    return {name: tracking_stats.summarize([v for i, v in per_question.items() if origin.get(i) == kind]) for name, kind in GROUPS.items()}


def summarize_round(round_row: dict, tracking_set: dict, answers: list[dict], expected: int) -> dict:
    """What one round found, to be stored with it. The cost is read from the call records of the round."""
    per_question = _per_question(answers)
    stats = tracking_stats.summarize(list(per_question.values()))
    cost, calls = api_calls.run_cost(round_row["id"])
    started = datetime.fromisoformat(round_row["started_at"]) if round_row.get("started_at") else None
    models = sorted({a["model_version"] for a in answers if a["model_version"]})
    return {
        **_model_check(tracking_set, models),
        **(stats or {"mentions": 0, "answers": 0, "questions": 0, "rate": None, "low": None, "high": None}),
        "expected_answers": expected, "stored_answers": len(answers), "unclassified": sum(1 for a in answers if a["is_hit"] is None),
        "per_question": tracking_stats.per_question_rates(per_question), "groups": _groups(per_question, tracking_set),
        "model_versions": models, "engine": round_row["engine"],
        "set_version": tracking_set["version"], "method": tracking_stats.METHOD, "cost_usd": str(cost), "calls": calls,
        "seconds": None if started is None else int((datetime.now(timezone.utc) - started).total_seconds()),
    }


# -- starting rounds and locking the baseline ------------------------------------------------------------------------------


def start_next_baseline_round(workspace_id: int, now: datetime | None = None) -> tuple[dict, bool]:
    """
    Start round 1 of the baseline, or round 2 when round 1 is done and the gap has passed. Asking again returns the round that is
    there. Raises repo.NoDraft when the workspace has no approved tracking set, repo.BaselineLocked when the baseline is locked,
    and NotYet with the reason when the next round cannot start.
    """
    now = now or datetime.now(timezone.utc)
    tracking_set = repo.get_active(workspace_id)
    if tracking_set is None:
        raise NotYet("Approve the tracking questions first.")
    if repo.get_baseline(tracking_set["id"]) is not None:
        raise repo.BaselineLocked(workspace_id)
    rounds = {r["seq"]: r for r in repo.list_rounds(tracking_set["id"]) if r["kind"] == "baseline"}
    if 1 not in rounds:
        return repo.start_round(workspace_id, tracking_set["id"], "baseline", 1, settings.answer_engine)
    first = rounds[1]
    if 2 in rounds:
        return rounds[2], False
    if first["status"] in ("queued", "running"):
        return first, False  # a double click: the first round is there
    if first["status"] != "done":
        raise NotYet("The first round failed. Try it again.")
    ready = datetime.fromisoformat(first["finished_at"]) + timedelta(days=settings.tracking_baseline_gap_days)
    if now < ready:
        raise NotYet(f"The second round can start on {ready.strftime('%B')} {ready.day}.")
    if first["engine"] != settings.answer_engine:
        raise NotYet("The first round used another AI tool. A baseline needs the same AI tool in both rounds.")
    return repo.start_round(workspace_id, tracking_set["id"], "baseline", 2, settings.answer_engine)


def lock_baseline_if_ready(workspace_id: int) -> dict | None:
    """
    When both rounds of the active set are done, join them and lock the baseline, once. Returns the baseline, or None when the
    rounds are not both done. Calling it again returns the same baseline and changes nothing.
    """
    tracking_set = repo.get_active(workspace_id)
    if tracking_set is None:
        return None
    existing = repo.get_baseline(tracking_set["id"])
    if existing is not None:
        return existing
    rounds = {r["seq"]: r for r in repo.list_rounds(tracking_set["id"]) if r["kind"] == "baseline" and r["status"] == "done"}
    if 1 not in rounds or 2 not in rounds:
        return None
    return _lock(workspace_id, tracking_set, rounds[1], rounds[2])


def lock_baseline_from_earliest(workspace_id: int) -> dict | None:
    """
    The baseline of a new question set that ran next to the old one: its two earliest done rounds, the same rule as before. Returns
    the baseline, or None when the set has fewer than two done rounds. Asking again returns the same baseline.
    """
    tracking_set = repo.get_active(workspace_id)
    if tracking_set is None:
        return None
    existing = repo.get_baseline(tracking_set["id"])
    if existing is not None:
        return existing
    done = sorted((r for r in repo.list_rounds(tracking_set["id"]) if r["status"] == "done"), key=lambda r: (r["finished_at"], r["seq"]))
    if len(done) < 2:
        return None
    return _lock(workspace_id, tracking_set, done[0], done[1])


def _lock(workspace_id: int, tracking_set: dict, first: dict, second: dict) -> dict:
    if first["engine"] != second["engine"]:
        raise NotYet("The two rounds used different AI tools, so they cannot make a baseline.")
    answers = repo.answers_of(first["id"]) + repo.answers_of(second["id"])
    combined = tracking_stats.summarize(list(_per_question(answers).values()))
    models = {"round_1": first["summary"].get("model_versions", []), "round_2": second["summary"].get("model_versions", [])}
    summary = {
        "combined": combined,
        "round_1": {k: first["summary"].get(k) for k in ("mentions", "answers", "rate", "low", "high")},
        "round_2": {k: second["summary"].get(k) for k in ("mentions", "answers", "rate", "low", "high")},
        # The wobble that was measured between the two rounds.
        "difference": tracking_stats.difference(first["summary"], second["summary"]),
        "per_question": tracking_stats.per_question_rates(_per_question(answers)), "groups": _groups(_per_question(answers), tracking_set),
        "method": tracking_stats.METHOD,
    }
    meta = {
        "set_version": tracking_set["version"], "category_id": tracking_set["category_id"], "category_version": tracking_set["category_version"],
        "engine": first["engine"], "model_versions": models, "same_model_versions": models["round_1"] == models["round_2"],
        "round_dates": {"round_1": first["finished_at"], "round_2": second["finished_at"]},
    }
    baseline, created = repo.lock_baseline(workspace_id, tracking_set["id"], [first["id"], second["id"]], meta, summary)
    if created:
        logger.info("Workspace %s: baseline locked from rounds %s and %s", workspace_id, first["id"], second["id"])
    return baseline
