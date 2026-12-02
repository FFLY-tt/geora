"""
The review of a question set before it is locked.

A new set is made as a draft: generate it, let a person change single questions, remove them, ask for a new one, and approve it.
Approving locks the version (the database refuses any change after that) and makes it the one the free diagnosis uses. Until
then the diagnosis never sees it. Every change is checked again by the rules (five questions in each tier, the names rule, no
repeats) and a set that fails them cannot be approved. Every change and the approval are written to the review log.
"""

import logging

from diagnosis.engines import citation_engine as engine
from diagnosis.engines import tiered_questions as tq
from shared.db.repositories import categories, competitor_lists
from shared.db.repositories import question_sets as repo

logger = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 300
REGENERATE_ATTEMPTS = 3


class ChecksFailed(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


class BadQuestion(ValueError):
    """The new words of a question cannot be used. The message is safe to show."""


def _companies(category_id: str) -> list[dict]:
    return categories.list_assignments_in_category(category_id)


def check_set(questions: list[str], tiers: list[int], brand_terms: list[dict], allowed: list[str], other_names: list[str] = ()) -> dict:
    """
    The rules for a whole set. Returns {problems: [sentence], by_question: {index: [issue]}, counts: {tier: n}, ready: bool}.
    No model call. The model review runs when a question is made, not on every change.
    """
    problems: list[str] = []
    by_question: dict[int, list[str]] = {}
    counts = {tier: 0 for tier in tq.TIERS}
    for index, (question, tier) in enumerate(zip(questions, tiers)):
        if not question.strip():
            by_question[index] = ["is empty"]
            continue
        counts[tier] = counts.get(tier, 0) + 1
        issues = tq._tier_issues(tier, question, brand_terms, allowed, other_names)
        repeat = engine.near_duplicate_of(question, [q for q in questions[:index] if q.strip()])
        if repeat:
            issues.append(f"repeats another question: {repeat!r}")
        if issues:
            by_question[index] = issues
    for tier in tq.TIERS:
        if counts[tier] != tq.PER_TIER:
            problems.append(f"Tier {tier} has {counts[tier]} questions and needs {tq.PER_TIER}.")
    if len(questions) != len(tq.TIERS) * tq.PER_TIER or len(tiers) != len(questions):
        problems.append("The set has the wrong number of questions.")
    for index, issues in sorted(by_question.items()):
        problems.append(f"Question {index + 1} {issues[0]}.")
    return {"problems": problems, "by_question": by_question, "counts": counts, "ready": not problems}


def _view(category_id: str, draft: dict) -> dict:
    competitors = competitor_lists.get(category_id) or {}
    allowed = (
        [*competitors.get("selected", []), *[a for main in competitors.get("selected", []) for a in competitors.get("aliases", {}).get(main, [])]]
        if competitors.get("status") == "approved" else []
    )
    others = [c["name"] for c in competitors.get("candidates", [])]
    questions, tiers = draft["questions"], draft.get("tiers") or []
    checks = check_set(questions, tiers, _companies(category_id), allowed, others)
    return {
        "category_id": category_id, "category_name": draft["category_name"], "version": draft["version"], "revision": draft["revision"],
        "questions": [
            {"index": i, "tier": tiers[i] if i < len(tiers) else None, "question": q, "issues": checks["by_question"].get(i, [])}
            for i, q in enumerate(questions)
        ],
        "counts": {str(k): v for k, v in checks["counts"].items()}, "problems": checks["problems"], "ready": checks["ready"],
        "competitors": allowed, "generated_on": draft.get("generated_on"),
    }


def view(category_id: str) -> dict | None:
    draft = repo.get_draft(category_id)
    return _view(category_id, draft) if draft else None


def create_draft(category_id: str, actor: str, ask=None, review=None) -> dict:
    """
    Make a new draft for a category with the approved list of competitors. Raises competitor_lists.NotApproved when the list
    was not reviewed, repo.DraftExists when there is a draft already, and ChecksFailed when no usable set came out.
    """
    record = repo.get_category(category_id)
    if record is None:
        raise KeyError(category_id)
    allowed = competitor_lists.approved_names(category_id)
    if repo.get_draft(category_id) is not None:
        raise repo.DraftExists(category_id)
    version_record, attempts = tq.generate_tiered_question_set(record["category_description"], _companies(category_id), allowed, ask=ask, review=review)
    if version_record is None:
        problems = [f"Tier {t['tier']}: {q['issues'][0]}" for a in attempts[-1:] for t in a["tiers"] for q in t["questions"] if q["issues"]][:5]
        raise ChecksFailed(problems or ["No usable set came out after several tries."])
    version_record["status"] = "draft"
    repo.add_draft(category_id, version_record, actor)
    logger.info("Category %s: draft question set made with %d competitor names", category_id, len(allowed))
    return view(category_id)


def remake_draft(category_id: str, revision: int, actor: str, ask=None, review=None) -> dict:
    """
    One step: write a new draft from the latest approved list of competitors and put it in place of the current draft. The new
    draft is made first, so when it cannot be made the old draft stays. `revision` is the one the page loaded.
    """
    record = repo.get_category(category_id)
    if record is None:
        raise KeyError(category_id)
    allowed = competitor_lists.approved_names(category_id)
    draft = repo.get_draft(category_id)
    if draft is None:
        raise repo.NoDraft(category_id)
    if draft["revision"] != revision:
        raise repo.StaleDraft(category_id)
    version_record, attempts = tq.generate_tiered_question_set(record["category_description"], _companies(category_id), allowed, ask=ask, review=review)
    if version_record is None:
        problems = [f"Tier {t['tier']}: {q['issues'][0]}" for a in attempts[-1:] for t in a["tiers"] for q in t["questions"] if q["issues"]][:5]
        raise ChecksFailed(problems or ["No usable set came out after several tries."])
    version_record["status"] = "draft"
    repo.replace_draft(category_id, revision, version_record, actor)
    logger.info("Category %s: draft replaced by a new one with %d competitor names", category_id, len(allowed))
    return view(category_id)


def _tiers_of(draft: dict) -> list[int]:
    return list(draft.get("tiers") or [])


def _clean_text(text: str) -> str:
    text = " ".join((text or "").split())
    if not text:
        raise BadQuestion("Please write the question.")
    if len(text) > MAX_QUESTION_CHARS:
        raise BadQuestion("This question is too long.")
    return text


def _need_draft(category_id: str) -> dict:
    draft = repo.get_draft(category_id)
    if draft is None:
        raise repo.NoDraft(category_id)
    return draft


def _index(draft: dict, index: int) -> None:
    if not 0 <= index < len(draft["questions"]):
        raise BadQuestion("There is no such question.")


def edit_question(category_id: str, index: int, text: str, revision: int, actor: str) -> dict:
    draft = _need_draft(category_id)
    _index(draft, index)
    text = _clean_text(text)
    questions = list(draft["questions"])
    before, questions[index] = questions[index], text
    repo.update_draft(category_id, revision, actor, "question_edited", questions, {"index": index, "tier": _tiers_of(draft)[index], "before": before, "after": text})
    return view(category_id)


def remove_question(category_id: str, index: int, revision: int, actor: str) -> dict:
    draft = _need_draft(category_id)
    _index(draft, index)
    questions = list(draft["questions"])
    before, questions[index] = questions[index], ""
    repo.update_draft(category_id, revision, actor, "question_removed", questions, {"index": index, "tier": _tiers_of(draft)[index], "before": before})
    return view(category_id)


def regenerate_question(category_id: str, index: int, revision: int, actor: str, ask_one=None, review=None) -> dict:
    """Ask for a new question in the place of one. It must pass the rules and the model review, or nothing changes."""
    draft = _need_draft(category_id)
    _index(draft, index)
    tier = _tiers_of(draft)[index]
    allowed = competitor_lists.approved_names(category_id)
    companies = _companies(category_id)
    others_named = [c["name"] for c in (competitor_lists.get(category_id) or {}).get("candidates", [])]
    description = draft["category_description"]
    questions = list(draft["questions"])
    others = [q for i, q in enumerate(questions) if i != index and q.strip()]
    ask_one = ask_one or tq.ask_one
    review = review or engine._call_deepseek_for_question_review
    refused: list[str] = [f"{questions[index]} (a person asked for a different question)"] if questions[index].strip() else []
    last = ["No new question passed the checks."]
    for _ in range(REGENERATE_ATTEMPTS):
        candidate = _clean_text(ask_one(tier, description, allowed, others, refused))
        issues = tq._tier_issues(tier, candidate, companies, allowed, others_named)
        repeat = engine.near_duplicate_of(candidate, others)
        if repeat:
            issues.append(f"repeats another question: {repeat!r}")
        if not issues:
            verdict = review(description, [candidate], system_prompt=tq._review_prompt(tier))[0]
            if not verdict["passes"]:
                issues.append(f"the review failed it: {verdict['reason']}")
        if not issues:
            before, questions[index] = questions[index], candidate
            repo.update_draft(category_id, revision, actor, "question_regenerated", questions, {"index": index, "tier": tier, "before": before, "after": candidate})
            return view(category_id)
        refused.append(f"{candidate} ({'; '.join(issues)})")
        last = issues
    raise ChecksFailed(last)


def approve(category_id: str, revision: int, actor: str) -> int:
    """Lock the draft after the rules passed on exactly the words that are in it now. Returns the version."""
    draft = _need_draft(category_id)
    if draft["revision"] != revision:
        raise repo.StaleDraft(category_id)
    shown = _view(category_id, draft)
    if not shown["ready"]:
        raise ChecksFailed(shown["problems"])
    version = repo.approve_draft(category_id, revision, actor)
    logger.info("Category %s: question set version %s approved by %s", category_id, version, actor)
    return version


def discard(category_id: str, actor: str) -> int:
    return repo.discard_draft(category_id, actor)
