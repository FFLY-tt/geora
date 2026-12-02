"""
The question set of paid tracking for one workspace (docs/08_value_and_measurement.md, section 3.1): 30 questions.

  - the first 15 are the approved, locked questions of the workspace's category, word for word (tiers 1 to 3, 5 each);
  - the last 15 are written for the customer's own use cases, from the fact library and the competitors the customer confirmed,
    in the same three tiers with the same names rule: the customer's own name is never in a question, and a competitor name
    only in tier 3.

The 15 customer questions are a draft that a person changes in /admin (edit, ask for a new one, remove) and approves. Approving
joins them with the 15 of the category and locks the set as a version of the workspace. A tier 3 question of the category that
names the customer is kept in the set but marked `skipped`: it is not asked and not counted, as on the free page.
"""

import logging

from diagnosis.engines import _question_sets as question_sets
from diagnosis.engines import citation_engine as engine
from diagnosis.engines import tiered_questions as tq
from diagnosis.question_review import BadQuestion, ChecksFailed, check_set
from shared.db.models import Workspace
from shared.db.repositories import categories, competitor_lists, facts
from shared.db.repositories import tracking as repo
from shared.db.session import session_scope

logger = logging.getLogger(__name__)

CATEGORY_QUESTIONS = 15
CUSTOMER_QUESTIONS = 15
MIN_FACTS = 3
MAX_QUESTION_CHARS = 300
REGENERATE_ATTEMPTS = 3


class NotReady(Exception):
    """Something has to be done first. The message is one plain sentence that is safe to show."""


def competitor_key(workspace_id: int) -> str:
    """The key of the competitor list of a workspace in category_competitors, next to the lists of the categories."""
    return f"workspace:{workspace_id}"


def workspace_company(workspace_id: int) -> dict:
    with session_scope() as session:
        row = session.get(Workspace, workspace_id)
        if row is None:
            raise KeyError(workspace_id)
        return {"company_name": row.name, "domain": row.domain or ""}


def category_set(workspace_id: int) -> dict:
    """The approved question set of the category of the workspace's website. Raises NotReady with the reason when there is none."""
    company = workspace_company(workspace_id)
    assignment = question_sets.get_company_assignment(company["domain"]) if company["domain"] else None
    if not assignment:
        raise NotReady("Run the free check for this website first, so we know its kind of product.")
    current = question_sets.get_current_question_set(assignment["category_id"])
    tiers = (current or {}).get("tiers") or []
    if current is None or len(current["questions"]) != CATEGORY_QUESTIONS or len(tiers) != CATEGORY_QUESTIONS:
        raise NotReady("The kind of product of this website has no approved set of 15 questions in three groups yet.")
    return current


def _brand_terms(workspace_id: int, category_id: str) -> list[dict]:
    terms = [workspace_company(workspace_id)]
    seen = {terms[0]["domain"]}
    for company in categories.list_assignments_in_category(category_id):
        if company["domain"] not in seen:
            terms.append(company)
            seen.add(company["domain"])
    return terms


def _facts_text(workspace_id: int) -> str:
    return "\n".join(f"- {fact.field}: {fact.value}" for fact in facts.list_facts(workspace_id))


def _description(category: dict, workspace_id: int) -> str:
    """What the question writer reads: the category, the facts of the customer's product, and the questions that already exist."""
    asked = "\n".join(f"- {q}" for q in category["questions"])
    return (
        f"{category['category_description']}\n\n"
        "WHAT THE CUSTOMER'S PRODUCT DOES AND WHO BUYS IT (facts). Write questions about the situations of the people who would buy it. "
        "Never write the name of the company.\n"
        f"{_facts_text(workspace_id)}\n\n"
        "QUESTIONS THAT ARE ASKED ALREADY. Do not repeat or reword them.\n"
        f"{asked}"
    )


def competitors_for(workspace_id: int) -> list[dict]:
    """The names the customer's competitor list starts from: the kept names of the category, with their aliases."""
    category = category_set(workspace_id)
    kept = competitor_lists.get(category["category_id"]) or {}
    names = [c for c in kept.get("candidates", []) if c["name"] in kept.get("selected", []) or c["name"] in competitor_lists.flat_aliases(kept.get("aliases", {}))]
    return [{"name": c["name"], "source": "category list", "mentions": c.get("mentions", 0), "answer_ids": c.get("answer_ids", [])} for c in names]


def start_competitors(workspace_id: int) -> dict:
    """Make the competitor list of the workspace from the category's kept names. Names a person added stay. Safe to repeat."""
    stored = competitor_lists.save_candidates(competitor_key(workspace_id), competitors_for(workspace_id), "tracking-v1")
    return stored


def _split(draft: dict) -> tuple[list[str], list[str], list[int]]:
    questions = draft["questions"]
    category = [q["text"] for q in questions[:CATEGORY_QUESTIONS]]
    customer = [q["text"] for q in questions[CATEGORY_QUESTIONS:]]
    tiers = [q["tier"] for q in questions[CATEGORY_QUESTIONS:]]
    return category, customer, tiers


def _lists(workspace_id: int) -> dict:
    found = competitor_lists.get(competitor_key(workspace_id)) or {}
    selected = found.get("selected", []) if found.get("status") == "approved" else []
    aliases = found.get("aliases", {})
    allowed = [*selected, *[a for main in selected for a in aliases.get(main, [])]]
    return {"selected": selected, "allowed": allowed, "others": [c["name"] for c in found.get("candidates", [])], "status": found.get("status")}


def _view(draft: dict) -> dict:
    workspace_id = draft["workspace_id"]
    category_texts, customer, tiers = _split(draft)
    lists = _lists(workspace_id)
    terms = _brand_terms(workspace_id, draft["category_id"])
    checks = check_set(customer, tiers, terms, lists["allowed"], lists["others"])
    by_question = {i: list(issues) for i, issues in checks["by_question"].items()}
    problems = list(checks["problems"])
    for i, text in enumerate(customer):
        if text.strip():
            repeat = engine.near_duplicate_of(text, category_texts)
            if repeat:
                by_question.setdefault(i, []).append(f"repeats a question of the category: {repeat!r}")
                problems.append(f"Question {CATEGORY_QUESTIONS + i + 1} repeats a question of the category.")
    return {
        "workspace_id": workspace_id, "version": draft["version"], "revision": draft["revision"], "category_id": draft["category_id"],
        "category_version": draft["category_version"],
        "questions": [
            {
                "index": i, "origin": q["origin"], "tier": q["tier"], "question": q["text"], "skipped": bool(q.get("skipped")),
                "issues": by_question.get(i - CATEGORY_QUESTIONS, []) if i >= CATEGORY_QUESTIONS else [],
            }
            for i, q in enumerate(draft["questions"])
        ],
        "counts": {str(k): v for k, v in checks["counts"].items()}, "problems": problems, "ready": not problems,
        "competitors": lists["selected"],
    }


def view(workspace_id: int) -> dict | None:
    draft = repo.get_draft(workspace_id)
    return _view(draft) if draft else None


def _compose(category: dict, customer: list[str], customer_tiers: list[int], company: dict) -> list[dict]:
    questions = []
    for text, tier in zip(category["questions"], category["tiers"]):
        questions.append({"text": text, "tier": tier, "origin": "category", "skipped": bool(tier == 3 and tq.names_company(text, company["company_name"], company["domain"]))})
    for text, tier in zip(customer, customer_tiers):
        questions.append({"text": text, "tier": tier, "origin": "customer", "skipped": False})
    return questions


def create_draft(workspace_id: int, actor: str, ask=None, review=None) -> dict:
    """
    Write the 15 customer questions with the facts and the confirmed competitors, join them with the 15 of the category and
    store the 30 as a draft. Raises NotReady (no category set, too few facts, competitors not confirmed), repo.DraftExists, and
    ChecksFailed when no usable set came out.
    """
    category = category_set(workspace_id)
    competitors = _lists(workspace_id)
    if competitors["status"] != "approved":
        raise NotReady("Confirm the competitors of this customer first.")
    if len(facts.list_facts(workspace_id)) < MIN_FACTS:
        raise NotReady(f"Add at least {MIN_FACTS} facts about the product first.")
    if repo.get_draft(workspace_id) is not None:
        raise repo.DraftExists(workspace_id)
    company = workspace_company(workspace_id)
    version_record, attempts = tq.generate_tiered_question_set(
        _description(category, workspace_id), _brand_terms(workspace_id, category["category_id"]), competitors["selected"], ask=ask, review=review
    )
    if version_record is None:
        problems = [f"Tier {t['tier']}: {q['issues'][0]}" for a in attempts[-1:] for t in a["tiers"] for q in t["questions"] if q["issues"]][:5]
        raise ChecksFailed(problems or ["No usable set came out after several tries."])
    questions = _compose(category, version_record["questions"], version_record["tiers"], company)
    details = {
        "generation_method_version": version_record["generation_method_version"], "model": version_record["model"],
        "generated_on": version_record["generated_on"], "competitor_names": competitors["selected"], "auto_check": version_record["auto_check"],
    }
    repo.add_draft(workspace_id, category["category_id"], category["version"], questions, details, actor)
    logger.info("Workspace %s: tracking set draft made with %d competitor names", workspace_id, len(competitors["selected"]))
    return view(workspace_id)


def _need_draft(workspace_id: int) -> dict:
    draft = repo.get_draft(workspace_id)
    if draft is None:
        raise repo.NoDraft(workspace_id)
    return draft


def _customer_index(draft: dict, index: int) -> None:
    if not CATEGORY_QUESTIONS <= index < len(draft["questions"]):
        raise BadQuestion("Only the 15 questions about this customer can be changed. The first 15 come from the kind of product.")


def _clean(text: str) -> str:
    text = " ".join((text or "").split())
    if not text:
        raise BadQuestion("Please write the question.")
    if len(text) > MAX_QUESTION_CHARS:
        raise BadQuestion("This question is too long.")
    return text


def edit_question(workspace_id: int, index: int, text: str, revision: int, actor: str) -> dict:
    draft = _need_draft(workspace_id)
    _customer_index(draft, index)
    text = _clean(text)
    questions = [dict(q) for q in draft["questions"]]
    before, questions[index]["text"] = questions[index]["text"], text
    repo.update_draft(workspace_id, revision, actor, "question_edited", questions, {"index": index, "tier": questions[index]["tier"], "before": before, "after": text})
    return view(workspace_id)


def remove_question(workspace_id: int, index: int, revision: int, actor: str) -> dict:
    draft = _need_draft(workspace_id)
    _customer_index(draft, index)
    questions = [dict(q) for q in draft["questions"]]
    before, questions[index]["text"] = questions[index]["text"], ""
    repo.update_draft(workspace_id, revision, actor, "question_removed", questions, {"index": index, "tier": questions[index]["tier"], "before": before})
    return view(workspace_id)


def regenerate_question(workspace_id: int, index: int, revision: int, actor: str, ask_one=None, review=None) -> dict:
    """A new customer question in the place of one. It must pass the rules and the model review, or nothing changes."""
    draft = _need_draft(workspace_id)
    _customer_index(draft, index)
    category = category_set(workspace_id)
    lists = _lists(workspace_id)
    terms = _brand_terms(workspace_id, draft["category_id"])
    questions = [dict(q) for q in draft["questions"]]
    tier = questions[index]["tier"]
    description = _description(category, workspace_id)
    others = [q["text"] for i, q in enumerate(questions) if i != index and q["text"].strip()]
    ask_one = ask_one or tq.ask_one
    review = review or engine._call_deepseek_for_question_review
    refused = [f"{questions[index]['text']} (a person asked for a different question)"] if questions[index]["text"].strip() else []
    last = ["No new question passed the checks."]
    for _ in range(REGENERATE_ATTEMPTS):
        candidate = _clean(ask_one(tier, description, lists["selected"], others, refused))
        issues = tq._tier_issues(tier, candidate, terms, lists["allowed"], lists["others"])
        repeat = engine.near_duplicate_of(candidate, others)
        if repeat:
            issues.append(f"repeats another question: {repeat!r}")
        if not issues:
            verdict = review(description, [candidate], system_prompt=tq._review_prompt(tier))[0]
            if not verdict["passes"]:
                issues.append(f"the review failed it: {verdict['reason']}")
        if not issues:
            before, questions[index]["text"] = questions[index]["text"], candidate
            repo.update_draft(workspace_id, revision, actor, "question_regenerated", questions, {"index": index, "tier": tier, "before": before, "after": candidate})
            return view(workspace_id)
        refused.append(f"{candidate} ({'; '.join(issues)})")
        last = issues
    raise ChecksFailed(last)


def approve(workspace_id: int, revision: int, actor: str) -> dict:
    """Lock the draft as the tracking set of the workspace, after the rules passed on exactly the words in it now."""
    draft = _need_draft(workspace_id)
    if draft["revision"] != revision:
        raise repo.StaleDraft(workspace_id)
    shown = _view(draft)
    if not shown["ready"]:
        raise ChecksFailed(shown["problems"])
    locked = repo.approve_draft(workspace_id, revision, actor)
    logger.info("Workspace %s: tracking set version %s approved by %s", workspace_id, locked["version"], actor)
    return locked


def discard(workspace_id: int, actor: str) -> int:
    return repo.discard_draft(workspace_id, actor)
