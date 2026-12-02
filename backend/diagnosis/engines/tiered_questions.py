"""
Buyer questions in three tiers, the rule about names in them, and how a question set is made in tiers.

Tiers (docs/08_value_and_measurement.md, section 3.1):
  1. Category head terms, for example "best CRM software". No product or company names.
  2. Specific use cases, for example "CRM for dental clinics". No product or company names.
  3. Long tail and comparison, for example "alternative to X" or "X vs Y". May name a competitor.

The name of the company being tested is never in a question. A tier 3 question that names the company being tested is
left out for that company: it is not asked, and it is not counted. A set has 5 questions per tier, stored in tier order,
with the tier of each question in the `tiers` list of the version record. Older sets have no `tiers` and are used as they are.
"""

import logging
import re
from datetime import datetime, timezone

from diagnosis.engines import citation_engine as engine
from shared._text_format import PLAIN_LANGUAGE_FORMAT_RULES, sanitize_banned_formatting
from shared.config import settings
from shared.db.repositories import results

logger = logging.getLogger(__name__)

TIERS = (1, 2, 3)
PER_TIER = 5
MAX_ATTEMPTS = 3
MAX_COMPETITORS = 6

_NAMES_COMPARISON = re.compile(r"\b(?:alternatives?|vs\.?|versus|instead of|competitors?|compared? to|comparison)\b", re.IGNORECASE)

_SHARED_RULES = """
Write exactly {count} questions that a buyer would type into an AI assistant while choosing which product to buy.
Every question is about choosing a product. A how-to question or a question that asks for a definition is wrong.
The questions must be clearly different from each other: they differ in who asks or what they need most, not only in wording.
Do not put a website address in a question.

Respond with ONLY a JSON object, no other text, in this exact shape:
{{"queries": ["<question 1>", "<question 2>", "..."]}}
with exactly {count} entries.
""".strip()

_TIER_PROMPTS = {
    1: """
You are a B2B market research analyst. You will be given a short description of a product category, with no company name.

Tier 1 is category head terms: short, general questions such as "What is the best [category] software?" or
"Which [category] tools do companies use?". They are the questions a buyer asks at the very start.
Each question has at most 12 words and is only about the category itself. It has no job title, no type of company,
no industry, no size and no requirement. Each of the five asks for the category in a different way.
NEVER name any product, company or brand in a question, not even a famous one.

{rules}
""",
    2: """
You are a B2B market research analyst. You will be given a short description of a product category, with no company name.

Tier 2 is specific use cases: each question names one situation, such as a type of company, an industry, a team size or a
requirement, for example "[category] software for dental clinics" or "Which [category] tool works for a team of five?".
NEVER name any product, company or brand in a question, not even a famous one.

{rules}
""",
    3: """
You are a B2B market research analyst. You will be given a short description of a product category, with no company name,
and a list of competitor names.

Tier 3 is long tail and comparison questions, for example "What is a good alternative to [name]?" or
"[name A] vs [name B] for a small team" or "Which [category] tool is better than [name] for [need]?".
Use only names from the list you are given, spelled exactly like that. Use at least three different names in the five
questions, and never use a name that is not in the list. If the list is empty, write long tail questions with a very specific
need and use no name at all.

{rules}
""",
}

_REVIEW_WITHOUT_NAMES = """
You are reviewing test questions for a market research study. You will be given a product category description and a numbered
list of questions that are supposed to be what a real buyer would type into an AI assistant before knowing any vendor.

A question passes only if ALL of these are true:
- It asks which kind of product or tool to choose. A how-to, tutorial, process, definition or explanation question fails.
- A real buyer in this category would plausibly ask it.
- It does NOT name any product, company, brand or website, not even a famous one and not inside a comparison.
- It does not ask essentially the same thing as another question in the list.
{tier_line}

Respond with ONLY a JSON object, no other text, in this exact shape:
{{"reviews": [{{"index": 1, "passes": true or false, "reason": "<one sentence>"}}]}}
with exactly one entry per question in the numbered QUESTIONS list, using the question's number as index.

{format_rules}
"""

_REVIEW_COMPARISON = """
You are reviewing test questions for a market research study. You will be given a product category description and a numbered
list of long tail and comparison questions, such as "What is a good alternative to X?" or "X vs Y for a small team".

A question passes only if ALL of these are true:
- It asks which product or tool to choose, or how products compare. A how-to, tutorial or definition question fails.
- A real buyer in this category would plausibly ask it.
- It may name products. Names were chosen from real AI answers, so do NOT judge whether a named product is a close competitor. Judge only that the name is used the way a buyer would use it, in a comparison or when looking for an alternative.
- It does not ask essentially the same thing as another question in the list.

Respond with ONLY a JSON object, no other text, in this exact shape:
{{"reviews": [{{"index": 1, "passes": true or false, "reason": "<one sentence>"}}]}}
with exactly one entry per question in the numbered QUESTIONS list, using the question's number as index.

{format_rules}
"""

_TIER_LINES = {
    1: "- It is a head term question: short and general, not about one specific situation.",
    2: "- It is about one specific situation, such as a type of company, an industry or a requirement.",
}


def _prompt(tier: int, count: int) -> str:
    return _TIER_PROMPTS[tier].strip().format(rules=_SHARED_RULES.format(count=count)) + "\n\n" + PLAIN_LANGUAGE_FORMAT_RULES


def _review_prompt(tier: int) -> str:
    if tier == 3:
        return _REVIEW_COMPARISON.strip().format(format_rules=PLAIN_LANGUAGE_FORMAT_RULES)
    return _REVIEW_WITHOUT_NAMES.strip().format(tier_line=_TIER_LINES[tier], format_rules=PLAIN_LANGUAGE_FORMAT_RULES)


# -- names ---------------------------------------------------------------------------------------------------------------


def names_company(question: str, company_name: str, domain: str) -> bool:
    """Whether `question` names this company or its website. The check for the company being tested."""
    name = (company_name or "").strip()
    domain = (domain or "").strip().lower()
    if name and engine._product_name_in_text(name, question):
        return True
    return bool(domain and domain in question.lower())


def _is_company(name: str, term: dict) -> bool:
    """Whether a known product name is the company of `term`: its name, a part of its name, or the start of its domain."""
    name = name.strip().lower()
    company = (term.get("company_name") or "").strip().lower()
    stem = (term.get("domain") or "").strip().lower().split(".")[0]
    return bool(name) and (name == company or name in company.split() or name == stem or (bool(company) and company in name))


def competitor_names(category_id: str | None, excluded: list[dict], answers: list[str], limit: int = MAX_COMPETITORS) -> list[str]:
    """
    The product names that AI answers in this category mention most often, most mentioned first. Only names from the
    list of known products are counted, and never the companies in `excluded` (the ones that use the set). The names of
    the category's own list are used; when the category has none, the names of every industry are used.
    """
    known = engine.KNOWN_PRODUCT_NAMES.get(category_id or "") or engine.known_product_names()
    counts: dict[str, int] = {}
    for name in known:
        if name.lower() in engine._ORDINARY_WORD_PRODUCT_NAMES or any(_is_company(name, term) for term in excluded):
            continue
        total = sum(1 for answer in answers if engine._product_name_in_text(name, answer))
        if total:
            counts[name] = total
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [name for name, _ in ranked[:limit]]


def category_answers(domains: list[str]) -> list[str]:
    """The answer texts of the newest stored diagnosis of each domain, to find which products AI names most."""
    answers: list[str] = []
    for domain in domains:
        entry = results.newest_entry(domain)
        citation = next((d for d in (entry or {}).get("dimensions") or [] if d.get("dimension") == engine.DIMENSION_NAME), None)
        for query_result in ((citation or {}).get("details") or {}).get("per_query_results") or []:
            for run in query_result.get("runs") or []:
                if run.get("status") == "ok" and run.get("answer_text"):
                    answers.append(run["answer_text"])
    return answers


# -- checks --------------------------------------------------------------------------------------------------------------


def _tier_issues(tier: int, question: str, brand_terms: list[dict], allowed: list[str], other_names: list[str] = ()) -> list[str]:
    """
    The rule based problems of one question of one tier. Empty when it is fine. `other_names` are product names found for the
    category that may not be named (the candidates that were not kept, and in tiers 1 and 2 every candidate).
    """
    issues = []
    for term in brand_terms:
        if names_company(question, term.get("company_name") or "", term.get("domain") or ""):
            issues.append(f"contains the name of a company that uses the set: {term.get('company_name') or term.get('domain')}")
    if engine._DOMAIN_PATTERN.search(question):
        issues.append("contains a website domain")
    names = engine.product_names_in_question(question, other_names)
    if tier == 3:
        # "Google Tag Manager" is one allowed name: its parts are not other products.
        rest = question
        for name in sorted(allowed, key=len, reverse=True):
            rest = re.sub(re.escape(name), " ", rest, flags=re.IGNORECASE)
        names = engine.product_names_in_question(rest, [n for n in other_names if n.lower() not in {a.lower() for a in allowed}])
    if tier in (1, 2):
        issues += [f"contains the product name {name!r}" for name in names]
        if engine.buying_question_issue(question) is not None:
            issues.append("is not a question about which product to choose")
    else:
        allowed_lower = {a.lower() for a in allowed}
        issues += [f"names {name!r}, which is not in the list of competitors" for name in names if name.lower() not in allowed_lower]
        if engine.buying_question_issue(question) is not None and not _NAMES_COMPARISON.search(question):
            issues.append("is not a question about which product to choose")
    return issues


def check_tier(tier: int, category_description: str, questions: list[str], brand_terms: list[dict], allowed: list[str], review=None) -> dict:
    """
    One batch of one tier: right count, the rules above, no repeat of another question, and the model review.
    Returns {tier, right_count, passed, questions: [{question, issues, review}]}.
    """
    review = review or engine._call_deepseek_for_question_review
    entries = [{"question": q, "issues": _tier_issues(tier, q, brand_terms, allowed)} for q in questions]
    for index, entry in enumerate(entries):
        repeat = engine.near_duplicate_of(entry["question"], questions[:index])
        if repeat:
            entry["issues"].append(f"repeats another question: {repeat!r}")
    right_count = len(questions) == PER_TIER
    if questions and right_count:
        reviews = review(category_description, questions, system_prompt=_review_prompt(tier))
        for entry, verdict in zip(entries, reviews):
            entry["review"] = verdict
            if not verdict["passes"]:
                entry["issues"].append(f"the review failed it: {verdict['reason']}")
    return {"tier": tier, "right_count": right_count, "passed": right_count and all(not e["issues"] for e in entries), "questions": entries}


def _ask(tier: int, category_description: str, allowed: list[str], feedback=()) -> list[str]:
    user = category_description
    if tier == 3:
        user += "\n\nCOMPETITOR NAMES\n" + ("\n".join(f"- {name}" for name in allowed) if allowed else "(none)")
    if feedback:
        user += "\n\nEARLIER QUESTIONS THAT WERE REFUSED. Write different questions that avoid these problems.\n" + "\n".join(f"- {item}" for item in feedback)
    parsed = engine._post_deepseek_json(_prompt(tier, PER_TIER), user)
    found = parsed.get("queries")
    if not isinstance(found, list):
        raise ValueError(f"DeepSeek response missing expected fields: {parsed!r}")
    return [" ".join(q.split()) for q in found if isinstance(q, str) and q.strip()]


def ask_one(tier: int, category_description: str, allowed: list[str], others: list[str], refused: list[str]) -> str:
    """One new question for a tier, different from the other questions of the set and from the ones that were refused."""
    prompt = _prompt(tier, 1).replace("exactly 1 questions", "exactly 1 question").replace("exactly 1 entries", "exactly 1 entry")
    user = category_description
    if tier == 3:
        user += "\n\nCOMPETITOR NAMES\n" + ("\n".join(f"- {name}" for name in allowed) if allowed else "(none)")
    if others:
        user += "\n\nTHE OTHER QUESTIONS OF THE SET (do not repeat or reword them)\n" + "\n".join(f"- {q}" for q in others)
    if refused:
        user += "\n\nEARLIER QUESTIONS THAT WERE REFUSED. Write a different question that avoids these problems.\n" + "\n".join(f"- {r}" for r in refused)
    found = engine._post_deepseek_json(prompt, user).get("queries")
    if not isinstance(found, list) or len(found) != 1 or not isinstance(found[0], str):
        raise ValueError(f"DeepSeek response missing expected fields: {found!r}")
    return sanitize_banned_formatting(" ".join(found[0].split()))


def generate_tiered_question_set(
    category_description: str, brand_terms: list[dict], competitors: list[str] | None = None, max_attempts: int = MAX_ATTEMPTS, ask=None, review=None,
) -> tuple[dict | None, list[dict]]:
    """
    Make a set of 15 questions, 5 in each tier, from the category description alone. Each tier is asked with its own fixed
    prompt at temperature 0, then checked by the rules and the model review. A tier that passes is kept and a tier that fails
    is asked again, up to `max_attempts` times. Returns (version record, attempts). The record is None when a tier never passed:
    then nothing may be stored. The stored version is final: it is never changed.
    `ask` and `review` can be replaced in tests.
    """
    ask = ask or _ask
    allowed = list(competitors or [])
    chosen: dict[int, list[str]] = {}
    refused: dict[int, list[str]] = {tier: [] for tier in TIERS}
    attempts: list[dict] = []
    for number in range(1, max_attempts + 1):
        batch = {"attempt": number, "tiers": []}
        for tier in TIERS:
            if tier in chosen:
                continue
            raw = ask(tier, category_description, allowed, feedback=refused[tier]) if refused[tier] else ask(tier, category_description, allowed)
            questions = [sanitize_banned_formatting(q) for q in raw]
            checked = check_tier(tier, category_description, questions, brand_terms, allowed, review)
            batch["tiers"].append(checked)
            if checked["passed"]:
                chosen[tier] = questions
            else:
                refused[tier] = [f"{e['question']} ({'; '.join(e['issues'])})" for e in checked["questions"] if e["issues"]][:6]
        attempts.append(batch)
        if len(chosen) == len(TIERS):
            break
    if len(chosen) != len(TIERS):
        return None, attempts
    return {
        "questions": [q for tier in TIERS for q in chosen[tier]],
        "tiers": [tier for tier in TIERS for _ in chosen[tier]],
        "competitor_names": allowed,
        "status": "frozen",
        "generated_on": datetime.now(timezone.utc).date().isoformat(),
        "generation_method_version": engine.QUESTION_SET_METHOD_VERSION,
        "model": settings.deepseek_model,
        "kept_questions_from_earlier_version": 0,
        "auto_check": {"attempts": attempts},
    }, attempts


# -- using a set ---------------------------------------------------------------------------------------------------------


def split_for_company(question_set: dict, company_name: str, domain: str) -> dict:
    """
    The questions to ask for this company. `questions` and `tiers` are the ones asked. `left_out` are tier 3 questions that name
    the company: they are not asked and not counted. A set without tiers is used as it is.
    """
    questions = list(question_set["questions"])
    tiers = question_set.get("tiers")
    if not tiers or len(tiers) != len(questions):
        return {"questions": questions, "tiers": [None] * len(questions), "left_out": []}
    kept, kept_tiers, left_out = [], [], []
    for question, tier in zip(questions, tiers):
        if tier == 3 and names_company(question, company_name, domain):
            left_out.append({"question": question, "tier": tier})
        else:
            kept.append(question)
            kept_tiers.append(tier)
    return {"questions": kept, "tiers": kept_tiers, "left_out": left_out}


def tier_counts(per_query_results: list[dict], tiers_by_question: dict[str, int | None]) -> dict[str, dict]:
    """Per tier: questions asked, answers counted, and answers that mention the company. Empty for a set without tiers."""
    counts: dict[str, dict] = {}
    for entry in per_query_results:
        tier = tiers_by_question.get(entry["query"])
        if tier is None:
            continue
        slot = counts.setdefault(str(tier), {"questions": 0, "answers": 0, "mentions": 0})
        slot["questions"] += 1
        for run in entry["runs"]:
            if run.get("status") == "ok" and run.get("mention_classification") != "uncertain":
                slot["answers"] += 1
                slot["mentions"] += 1 if run.get("is_hit") else 0
    return counts
