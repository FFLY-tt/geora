"""
The review of a question set before it is locked.

A new set is made as a draft: generate it, let a person change single questions, remove them, ask for a new one, and approve it.
Approving locks the version (the database refuses any change after that) and makes it the one the free diagnosis uses. Until
then the diagnosis never sees it. Every change is checked again by the rules (five questions in each tier, the names rule, no
repeats) and a set that fails them cannot be approved. Every change and the approval are written to the review log.
"""

import logging
import re
from datetime import datetime, timezone

from diagnosis.engines import citation_engine as engine
from diagnosis.engines import tiered_questions as tq
from shared.config import settings
from shared.db.repositories import categories, competitor_lists
from shared.db.repositories import question_sets as repo

logger = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 300
NO_TERMS = "This kind of product has no category words yet. Write them first."
MAX_CATEGORY_WORDS = 12
MAX_CATEGORY_WORD_CHARS = 60
REGENERATE_ATTEMPTS = 3


class ChecksFailed(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


class NoCategory(KeyError):
    """The category does not exist."""


class BadQuestion(ValueError):
    """The new words of a question cannot be used. The message is safe to show."""


def _companies(category_id: str) -> list[dict]:
    """The customers of the category: workspaces and websites really submitted to the free diagnosis, not old test rows."""
    return categories.list_real_assignments_in_category(category_id)


def check_set(
    questions: list[str], tiers: list[int], brand_terms: list[dict], allowed: list[str], other_names: list[str] = (), groups: dict[str, list[str]] | None = None, category_terms=(),
    own: list[dict] = (),
) -> dict:
    """
    The rules for a whole set. Returns {problems: [sentence], by_question: {index: [issue]}, counts: {tier: n}, ready: bool}.
    A tier 3 question that names a company that uses the set is not a problem: it is listed in `notes` and is not counted for that
    company. No model call. The model review runs when a question is made, not on every change. With `groups` (the saved list of
    competitors, {main name: [aliases]}) every tier 3 question must name exactly one of them and no two may name the same one.
    """
    problems: list[str] = []
    by_question: dict[int, list[str]] = {}
    notes: dict[int, list[str]] = {}
    counts = {tier: 0 for tier in tq.TIERS}
    used: list[str] = []
    for index, (question, tier) in enumerate(zip(questions, tiers)):
        if not question.strip():
            by_question[index] = ["is empty"]
            continue
        counts[tier] = counts.get(tier, 0) + 1
        issues = tq._tier_issues(tier, question, brand_terms, allowed, other_names, category_terms, own)
        named = tq.company_notes(tier, question, brand_terms, own)
        if named:
            notes[index] = [f"names {', '.join(named)}, so it is not counted for that company"]
        repeat = tq.repeat_of(tier, question, questions[:index])
        if repeat:
            issues.append(f"repeats another question: {repeat!r}")
        if tier == 3 and groups is not None and not any(i.startswith("names ") for i in issues):
            named = tq.named_competitors(question, groups)
            if len(named) > 1:
                issues.append("names more than one competitor")
            elif not named:
                issues.append("does not name a competitor of the list")
            elif named[0] in used:
                issues.append(f"uses a competitor that another question already uses: {named[0]}")
            used += named
        if issues:
            by_question[index] = issues
    for tier in tq.TIERS:
        if counts[tier] != tq.PER_TIER:
            problems.append(f"Tier {tier} has {counts[tier]} questions and needs {tq.PER_TIER}.")
    if len(questions) != len(tq.TIERS) * tq.PER_TIER or len(tiers) != len(questions):
        problems.append("The set has the wrong number of questions.")
    for index, issues in sorted(by_question.items()):
        problems.append(f"Question {index + 1} {issues[0]}.")
    return {"problems": problems, "by_question": by_question, "notes": notes, "counts": counts, "ready": not problems}


def _lists(category_id: str) -> tuple[dict[str, list[str]], list[str], list[str]]:
    """The saved list of competitors: ({main name: [aliases]}, the mains by number of mentions, the names of every candidate)."""
    found = competitor_lists.get(category_id) or {}
    if found.get("status") != "approved":
        return {}, [], [c["name"] for c in found.get("candidates", [])]
    counts = {c["name"]: c.get("mentions_total", c.get("mentions", 0)) for c in found.get("candidates", [])}
    ranked = sorted(found["selected"], key=lambda name: (-counts.get(name, 0), name))
    return {main: list(found.get("aliases", {}).get(main, [])) for main in ranked}, ranked, [c["name"] for c in found.get("candidates", [])]


def _view(category_id: str, draft: dict) -> dict:
    groups, _ranked, others = _lists(category_id)
    allowed = [n for main, aliases in groups.items() for n in (main, *aliases)]
    questions, tiers = draft["questions"], draft.get("tiers") or []
    terms = competitor_lists.category_terms(category_id)
    if not terms:
        logger.warning("Category %s has no category words: questions are not checked for the product category", category_id)
    checks = check_set(questions, tiers, _companies(category_id), allowed, others, groups or None, terms)
    problems = list(checks["problems"])
    return {
        "category_id": category_id, "category_name": draft["category_name"], "version": draft["version"], "revision": draft["revision"],
        "questions": [
            {"index": i, "tier": tiers[i] if i < len(tiers) else None, "question": q, "issues": checks["by_question"].get(i, []), "notes": checks["notes"].get(i, [])}
            for i, q in enumerate(questions)
        ],
        "counts": {str(k): v for k, v in checks["counts"].items()}, "problems": problems, "ready": not problems and bool(terms), "category_terms": terms, "needs_category_terms": not terms,
        "competitors": allowed, "generated_on": draft.get("generated_on"),
    }


def set_category_terms(category_id: str, text: str) -> list[str]:
    """Save the category words (like "CRM") from a text where they are separated by commas. At least one word is needed."""
    if repo.get_category(category_id) is None:
        raise NoCategory(category_id)
    words = [w for w in (_clean_word(part) for part in re.split(r"[,\n]", text or "")) if w]
    if not words:
        raise BadQuestion("Please write at least one word.")
    if len(words) > MAX_CATEGORY_WORDS:
        raise BadQuestion("There are too many words.")
    return competitor_lists.set_category_terms(category_id, words)


def _clean_word(part: str) -> str:
    word = " ".join(part.split())
    if len(word) > MAX_CATEGORY_WORD_CHARS:
        raise BadQuestion("One of the words is too long.")
    return word


def view(category_id: str) -> dict | None:
    draft = repo.get_draft(category_id)
    return _view(category_id, draft) if draft else None


def check_start(category_id: str, kind: str, revision: int | None = None) -> None:
    """The checks before a draft is made, so the answer comes at once and not after the work: raises the same errors as the work."""
    if repo.get_category(category_id) is None:
        raise NoCategory(category_id)
    competitor_lists.approved_names(category_id)
    draft = repo.get_draft(category_id)
    if kind == "make" and draft is not None:
        raise repo.DraftExists(category_id)
    if kind == "remake":
        if draft is None:
            raise repo.NoDraft(category_id)
        if draft["revision"] != revision:
            raise repo.StaleDraft(category_id)


def _version_record(made: dict, groups: dict[str, list[str]], method: str) -> dict:
    return {
        "questions": made["questions"], "tiers": made["tiers"], "competitor_names": list(groups), "status": "draft",
        "generated_on": datetime.now(timezone.utc).date().isoformat(), "generation_method_version": engine.QUESTION_SET_METHOD_VERSION,
        "model": method, "kept_questions_from_earlier_version": 0,
        "auto_check": {"missing": made["missing"], "timed_out": made["timed_out"], "refused": made["refused"]},
    }


def make_draft(category_id: str, kind: str, revision: int | None, actor: str, progress=None, **hooks) -> dict:
    """
    The work of a draft job: write the 15 questions one by one (tiers.generate_draft) and store them as the draft of the category
    (kind "make") or in the place of the current draft (kind "remake", with the revision the page loaded). The questions that
    passed are stored even when time ran out: the places left empty are filled with "another one". Returns what the page shows
    about the work: {made, missing, timed_out}. The same errors as check_start can come up again here, because the world can
    change while the job waits.
    """
    check_start(category_id, kind, revision)
    record = repo.get_category(category_id)
    groups, ranked, others = _lists(category_id)
    made = tq.generate_draft(record["category_description"], _companies(category_id), groups, ranked, others, progress=progress, category_terms=competitor_lists.category_terms(category_id), **hooks)
    version_record = _version_record(made, groups, settings.deepseek_model)
    if kind == "make":
        repo.add_draft(category_id, version_record, actor)
    else:
        repo.replace_draft(category_id, revision, version_record, actor)
    logger.info("Category %s: draft %s, %d of 15 questions, %d competitors, timed out: %s", category_id, kind, 15 - len(made["missing"]), len(groups), made["timed_out"])
    return {"made": 15 - len(made["missing"]), "missing": len(made["missing"]), "timed_out": made["timed_out"]}


def create_draft(category_id: str, actor: str, progress=None, **hooks) -> dict:
    """The draft job done in one call, for scripts and tests: make the draft now and return what the page shows."""
    make_draft(category_id, "make", None, actor, progress, **hooks)
    return view(category_id)


def remake_draft(category_id: str, revision: int, actor: str, progress=None, **hooks) -> dict:
    """The remake job done in one call, for scripts and tests: the new draft takes the place of the current one."""
    make_draft(category_id, "remake", revision, actor, progress, **hooks)
    return view(category_id)


def paste_questions(text: str) -> list[str]:
    """The questions of a pasted text: one on each line. A number or a bullet in front of a line is dropped. Blank lines are skipped."""
    lines = [re.sub(r"^\s*(?:\d{1,2}\s*[.)、:]|[-*\u2022])\s*", "", line) for line in (text or "").splitlines()]
    return [_clean_text(line) for line in lines if line.strip()]


def paste_draft(category_id: str, text: str, revision: int | None, actor: str) -> dict:
    """
    Make the draft from 15 questions written by a person, in the order of five, five and five. A draft that exists is replaced when
    `revision` is the one the page loaded, and the answer is DraftExists when no revision is given. The rules run on the draft
    as for any other: a question that fails shows why. Nothing is approved here.
    """
    if repo.get_category(category_id) is None:
        raise KeyError(category_id)
    questions = paste_questions(text)
    total = len(tq.TIERS) * tq.PER_TIER
    if len(questions) != total:
        raise BadQuestion(f"We need {total} questions, one on each line. You wrote {len(questions)}.")
    groups, _ranked, _others = _lists(category_id)
    version_record = {
        "questions": questions, "tiers": [tier for tier in tq.TIERS for _ in range(tq.PER_TIER)], "competitor_names": list(groups), "status": "draft",
        "generated_on": datetime.now(timezone.utc).date().isoformat(), "generation_method_version": engine.QUESTION_SET_METHOD_VERSION,
        "model": "written by a person", "kept_questions_from_earlier_version": 0, "auto_check": {"pasted": True},
    }
    if repo.get_draft(category_id) is None:
        repo.add_draft(category_id, version_record, actor)
    elif revision is None:
        raise repo.DraftExists(category_id)
    else:
        repo.replace_draft(category_id, revision, version_record, actor)
    logger.info("Category %s: draft saved from %d pasted questions", category_id, total)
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
    """
    Ask for a new question in the place of one (an empty place too). It must pass the rules and the model review, or nothing changes.
    In tier 3 it is written for the first competitor, by mentions, that no other question of the tier uses.
    """
    draft = _need_draft(category_id)
    _index(draft, index)
    tier = _tiers_of(draft)[index]
    groups, ranked, others_named = _lists(category_id)
    companies = _companies(category_id)
    description = draft["category_description"]
    questions = list(draft["questions"])
    others = [q for i, q in enumerate(questions) if i != index and q.strip()]
    used = [c for i, q in enumerate(questions) if i != index and _tiers_of(draft)[i] == 3 for c in tq.named_competitors(q, groups)]
    competitor = next((c for c in ranked if c not in used), None) if tier == 3 else None
    ask_one = ask_one or tq.ask_one
    review = review or engine._call_deepseek_for_question_review
    refused: list[str] = [f"{questions[index]} (a person asked for a different question)"] if questions[index].strip() else []
    last = ["No new question passed the checks."]
    for _ in range(REGENERATE_ATTEMPTS):
        candidate = _clean_text(ask_one(tier, description, list(groups), others, refused, *([competitor] if competitor else [])))
        issues = tq.question_issues(tier, candidate, others, companies, groups, others_named, used, competitor_lists.category_terms(category_id))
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
        raise ChecksFailed([*shown["problems"], *([NO_TERMS] if shown["needs_category_terms"] else [])])
    version = repo.approve_draft(category_id, revision, actor)
    logger.info("Category %s: question set version %s approved by %s", category_id, version, actor)
    return version


def discard(category_id: str, actor: str) -> int:
    return repo.discard_draft(category_id, actor)
