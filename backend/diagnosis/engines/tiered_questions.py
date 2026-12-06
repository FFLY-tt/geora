"""
Buyer questions in three tiers, the rule about names in them, and how a question set is made in tiers.

Tiers (docs/08_value_and_measurement.md, section 3.1). Every question is written the way a real person talks to an AI assistant:
a full sentence, sometimes with a little background, never a short search term.
  1. Category questions, no product names. Five questions, each from a different angle: the best, the price and the free
     version, the easiest to learn, what experts recommend, the main pain.
  2. Specific situations, no product names. Five questions, one buyer situation each. Two of them ask how to do something.
  3. Alternatives, five questions. Each asks for an alternative to one competitor of the saved list, and each uses a different
     competitor. Never "X vs Y".

The name of the company being tested is never in a question, and no question has a year. A tier 3 question that names the company
being tested is left out for that company: it is not asked, and it is not counted. A set has 5 questions per tier, stored in tier
order, with the tier of each question in the `tiers` list of the version record. Older sets have no `tiers` and are used as they are.
"""

import logging
import re
import time
from datetime import datetime, timezone

from diagnosis.engines import citation_engine as engine
from shared import providers
from shared._text_format import PLAIN_LANGUAGE_FORMAT_RULES, sanitize_banned_formatting
from shared.config import settings
from shared.db.repositories import results

logger = logging.getLogger(__name__)

TIERS = (1, 2, 3)
PER_TIER = 5
MAX_ATTEMPTS = 3
MAX_COMPETITORS = 6

_NAMES_COMPARISON = re.compile(r"\b(?:alternatives?|vs\.?|versus|instead of|competitors?|compared? to|comparison)\b", re.IGNORECASE)
# Tier 3 asks for something other than one named product: "alternative to X", "better than X", "instead of X", "replace X".
_ASKS_FOR_ALTERNATIVE = re.compile(r"\b(?:alternatives?|than|instead of|replac\w*|switch\w*|moving (?:away )?from|options? other than)\b", re.IGNORECASE)
_VERSUS = re.compile(r"\b(?:vs\.?|versus)\b", re.IGNORECASE)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
# A name written with a domain ending, like "Monday.com", is written without it in a question.
_DOMAIN_ENDING = re.compile(r"\.(?:com|io|ai|app|co|net|org|dev|so|xyz|tech|cloud)$", re.IGNORECASE)

# Tier 1 questions differ by angle. Only two questions that mean the same and come from the same angle are repeats.
# Tier 3 questions share the words of "a good alternative to X for a small team": only the name and the need tell them apart.
TIER_1_DUPLICATE_THRESHOLD = 0.8
TIER_3_DUPLICATE_THRESHOLD = 0.8
ANGLES = (
    "the best option right now",
    "the price, and whether a free version exists",
    "the easiest one to learn and set up",
    "what people who work in this field recommend",
    "a problem the buyer has, asked as a request for advice or for a product",
)

# Every question is sent to the AI alone, so it must say what kind of product it is about. These phrases point at a category that
# the AI cannot see.
_VAGUE_PHRASES = re.compile(
    r"\b(?:this|that|these|those|such)\s+(?:kind|type|sort)s?\s+of\s+(?:tools?|products?|software|platforms?|apps?|solutions?)\b"
    r"|\b(?:these|those)\s+(?:tools|products|platforms|apps|solutions)\b"
    r"|\bthis\s+(?:category|tool|product|platform|software)(?![-\w])"
    r"|\ba\s+(?:tool|product|platform|app|software)\s+like\s+(?:this|that)\b"
    r"|\bwhich\s+one(?![-\w])|\bwhich\s+of\s+(?:these|them)\b",
    re.IGNORECASE,
)

# What a good question looks like, in the order of the three tiers. Written for the CRM category until the first approved set of
# another category can take its place.
EXAMPLE_QUESTIONS = {
    1: (
        "What is the best CRM software right now for small and mid-size businesses?",
        "What is the most affordable CRM for a small business that offers a free plan?",
        "Which CRM is the easiest to learn and set up?",
        "Which CRM do experienced sales managers recommend most?",
        "How can a small business stop losing track of leads and follow-ups in spreadsheets?",
    ),
    2: (
        "We're a 5 person sales team getting leads by phone, email and web forms. Which CRM should we use?",
        "What CRM works best for a remote sales team that needs to see who followed up last?",
        "Which CRM fits a marketing agency that manages leads for many clients?",
        "How do I automate follow-up emails for new leads without hiring a developer?",
        "What is the best way for a solo founder to organize a sales pipeline?",
    ),
    3: (
        "What is a good alternative to HubSpot for a small sales team that finds it too expensive?",
        "Salesforce is too complex for us. What are the best CRM alternatives for a 10 person company?",
        "Which CRM is easier to use than Zoho CRM for a small business owner?",
        "What is a good alternative to Pipedrive for a team that needs built in email marketing?",
        "I'm using Freshsales but want something simpler. What CRM should I switch to?",
    ),
}

_SHARED_RULES = """
Write exactly {count} questions in the words a real person uses when talking to an AI assistant: a whole sentence, and it may
carry a little background. Never a short search phrase. Never put a year in a question. Do not put a website address in a question.
The questions must be clearly different from each other.

Every question is sent to the AI on its own, with no other question and no description of the category. So each question must say
in its own words what kind of product it is about, with the name of the category, for example "CRM" or "accounting software". Never
point at the category with a phrase such as "this kind of tool", "these tools", "this category", "a tool like this" or "which one":
the AI cannot see what they point at. A question about a problem must ask for a product or for advice, not only describe the problem.

Respond with ONLY a JSON object, no other text, in this exact shape:
{{"queries": ["<question 1>", "<question 2>", "..."]}}
with exactly {count} entries.
""".strip()

_TIER_PROMPTS = {
    1: """
You are a B2B market research analyst. You will be given a short description of a product category, with no company name.

Tier 1 is category questions: what a buyer asks at the very start, about the whole category. Each question looks at the
category from a different angle. Use these angles, one per question, each one different:
- the best option right now
- the price, and whether a free version exists
- the easiest one to learn and set up
- what people who work in this field recommend
- a problem the buyer has, asked as a request for advice or for a product, for example
  "How can a small business stop losing track of leads and follow-ups in spreadsheets?". Never only ask what the problem is: the answer must be able to name products.
Do not name a type of company, an industry or a situation: that belongs to tier 2.
NEVER name any product, company or brand in a question, not even a famous one.

{rules}
""",
    2: """
You are a B2B market research analyst. You will be given a short description of a product category, with no company name.

Tier 2 is specific situations. Each question has ONE buyer situation, such as a small team, a remote team, a non technical
founder or an agency that serves many clients. Pick the buyers that this kind of product has most often. Do not pick rare
situations such as healthcare, banking or a very large company.
Two of the questions are how to questions, for example "How do I connect customer feedback to my roadmap?". The other questions
ask which tool or approach fits the situation.
NEVER name any product, company or brand in a question, not even a famous one.

{rules}
""",
    3: """
You are a B2B market research analyst. You will be given a short description of a product category, with no company name,
and a numbered list of competitor names.

Tier 3 is questions that look for an alternative. Each question asks for a better or different choice than ONE competitor, for
example "What is a good alternative to X for a small team?" or "X is too expensive for us. What are the best alternatives?".
Use the competitors in the order of the list, one for each question, so every question has a different competitor. Name that one
competitor, spelled exactly as in the list, and no other product. NEVER write "X vs Y" or "X or Y: which is better".
If the list is empty, write five questions with a very specific need and use no name at all.

{rules}
""",
}

_REVIEW_WITHOUT_NAMES = """
You are reviewing test questions for a market research study. You will be given a product category description and a numbered
list of questions that are supposed to be what a real person would ask an AI assistant before knowing any vendor.

A question passes only if ALL of these are true:
- It is a natural question that a real buyer would plausibly ask in this category. It may be a how to question.
- It makes sense when it is sent to an AI alone. It says in its own words what kind of product it is about, and it never points at the category with a phrase such as "this kind of tool", "these tools", "this category", "a tool like this" or "which one".
- A good answer to it can name products. A question that only asks what a problem is, or why people have it, fails.
- It does NOT name any product, company, brand or website, not even a famous one and not inside a comparison.
{tier_line}

Respond with ONLY a JSON object, no other text, in this exact shape:
{{"reviews": [{{"index": 1, "passes": true or false, "reason": "<one sentence>"}}]}}
with exactly one entry per question in the numbered QUESTIONS list, using the question's number as index.

{format_rules}
"""

_REVIEW_COMPARISON = """
You are reviewing test questions for a market research study. You will be given a product category description and a numbered
list of questions that ask for an alternative to one competitor, such as "What is a good alternative to X for a small team?".

A question passes only if ALL of these are true:
- It asks for an alternative or a better choice than one named product. A question that sets two products against each other ("X vs Y", "which is better, X or Y") fails.
- A real buyer in this category would plausibly ask it.
- It makes sense when it is sent to an AI alone: it never points at the category with a phrase such as "this kind of tool", "these tools", "this category", "a tool like this" or "which one".
- It names exactly one product. Names were chosen from real AI answers, so do NOT judge whether the named product is a close competitor.
- It does not ask essentially the same thing as another question in the list.

Respond with ONLY a JSON object, no other text, in this exact shape:
{{"reviews": [{{"index": 1, "passes": true or false, "reason": "<one sentence>"}}]}}
with exactly one entry per question in the numbered QUESTIONS list, using the question's number as index.

{format_rules}
"""

_TIER_LINES = {
    1: "- It looks at the whole category. It is not about one type of company, one industry or one situation.\n"
       "- It does not ask the same thing as another question in the list. Questions from different angles are different, even when the words are close. Only a question with nearly the same meaning and the same angle is a repeat.",
    2: "- It is about one buyer situation, such as one type of company or one need.\n- It does not ask essentially the same thing as another question in the list.",
}


def _examples(tier: int, examples: dict | None = None, label: str = "CRM") -> str:
    """The examples of a tier: `examples` is {tier: [questions]} written for the category named `label`. The CRM ones by default."""
    lines = "\n".join(f"- {q}" for q in (examples or EXAMPLE_QUESTIONS)[tier])
    return (
        f"EXAMPLES of good questions of this tier, written for the {label} category. Copy how they are built, not their words. Write the "
        f"questions for the category you are given and use its own category words, never \"{label}\" unless it is the category.\n" + lines
    )


def _prompt(tier: int, count: int, examples: dict | None = None, label: str = "CRM") -> str:
    return _TIER_PROMPTS[tier].strip().format(rules=_SHARED_RULES.format(count=count)) + "\n\n" + _examples(tier, examples, label) + "\n\n" + PLAIN_LANGUAGE_FORMAT_RULES


def _review_prompt(tier: int) -> str:
    if tier == 3:
        return _REVIEW_COMPARISON.strip().format(format_rules=PLAIN_LANGUAGE_FORMAT_RULES)
    return _REVIEW_WITHOUT_NAMES.strip().format(tier_line=_TIER_LINES[tier], format_rules=PLAIN_LANGUAGE_FORMAT_RULES)


def plain_name(name: str) -> str:
    """A competitor name as it is written in a question: no domain ending ("Monday.com" is "Monday") and nothing in brackets."""
    plain = re.sub(r"\s*[(\[][^)\]]*[)\]]", "", name).strip()
    return _DOMAIN_ENDING.sub("", plain) or name.strip()


def write_names(names: list[str]) -> list[str]:
    """The names of the saved list and the way each is written in a question, once each, longest first."""
    found: list[str] = []
    for name in names:
        for form in (name.strip(), plain_name(name)):
            if form and form.lower() not in {f.lower() for f in found}:
                found.append(form)
    return sorted(found, key=len, reverse=True)


def _without(text: str, names: list[str]) -> str:
    for name in write_names(names):
        text = re.sub(r"(?<!\w)" + re.escape(name) + r"(?!\w)", " ", text, flags=re.IGNORECASE)
    return text


def _listed_name_in_text(name: str, text: str) -> bool:
    """
    Whether a name of the saved competitor list is written in `text`. A name that a person ticked always counts, also when it is an
    ordinary word (Sage, Wave, Close), and also at the start of the question. An ordinary word still needs a capital letter, so
    "a wave of leads" is not the product. The rule of engine._product_name_in_text for ordinary words is for finding a company in an
    AI answer, not for checking a question.
    """
    name = name.strip()
    if not name:
        return False
    if name.lower() in engine._ORDINARY_WORD_PRODUCT_NAMES:
        return any(m.group(0)[:1].isupper() for m in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE))
    return engine._product_name_in_text(name, text)


def named_competitors(question: str, groups: dict[str, list[str]]) -> list[str]:
    """The main names of `groups` ({main name: [aliases]}) that the question names, by the main name or by an alias."""
    found = {}
    for main, aliases in groups.items():
        forms = [n for n in write_names([main, *aliases]) if _listed_name_in_text(n, question)]
        if forms:
            found[main] = max(forms, key=len).lower()
    # "Jira Product Discovery" contains "Jira": the longer name is the one that was written.
    return [main for main, form in found.items() if not any(form != other and re.search(r"(?<!\w)" + re.escape(form) + r"(?!\w)", other) for other in found.values())]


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


def names_category(question: str, category_terms) -> bool:
    """True when the question has one of the words of the category (whole words, any case). With no words, nothing can be judged."""
    terms = [t.strip() for t in category_terms or [] if isinstance(t, str) and t.strip()]
    return not terms or any(re.search(rf"(?<!\w){re.escape(t)}(?:s|es)?(?!\w)", question, re.IGNORECASE) for t in terms)


def company_notes(tier: int, question: str, brand_terms: list[dict], own: list[dict] = ()) -> list[str]:
    """
    The companies of `brand_terms` that a tier 3 question names. This is a reminder and not a problem: the question is not counted
    for that company (split_for_company), and stays in the set for the others. `own` are the companies that may never be named.
    """
    own_domains = {t.get("domain") for t in own}
    return [
        t.get("company_name") or t.get("domain")
        for t in brand_terms
        if tier == 3 and t.get("domain") not in own_domains and names_company(question, t.get("company_name") or "", t.get("domain") or "")
    ]


def _tier_issues(tier: int, question: str, brand_terms: list[dict], allowed: list[str], other_names: list[str] = (), category_terms=(), own: list[dict] = ()) -> list[str]:
    """
    The rule based problems of one question of one tier. Empty when it is fine. `allowed` are the names of the saved list of
    competitors (main names and aliases): they are never taken for a website address, and tier 3 may name them. `other_names` are
    product names found for the category that may not be named (the candidates that were not kept, and in tiers 1 and 2 every candidate).
    `category_terms` are the words of the category (like "CRM"): every question needs one, because it is sent to the AI alone. A tier 3
    question may name a competitor of the list instead: the name already tells the AI what kind of product it is. `own` are the
    companies that may never be named, in any tier. In tier 3 the other companies of `brand_terms` may be named (company_notes).
    """
    issues = []
    vague = _VAGUE_PHRASES.search(question)
    if vague:
        issues.append(f"points at the product with a vague phrase: {vague.group(0).lower()!r}")
    elif not names_category(question, [*category_terms, *(write_names(allowed) if tier == 3 else [])] if category_terms else ()):
        issues.append("does not say what kind of product it asks about")
    own_domains = {t.get("domain") for t in own}
    for term in brand_terms:
        if tier == 3 and term.get("domain") not in own_domains:
            continue  # a tier 3 question that names another company is only left out for that company: see company_notes
        if names_company(question, term.get("company_name") or "", term.get("domain") or ""):
            issues.append(f"contains the name of a company that uses the set: {term.get('company_name') or term.get('domain')}")
    if engine._DOMAIN_PATTERN.search(_without(question, allowed)):
        issues.append("contains a website domain")
    if _YEAR.search(question):
        issues.append("contains a year")
    allowed_lower = {n.lower() for n in write_names(allowed)}
    if tier == 3:
        # "Google Tag Manager" is one allowed name: its parts are not other products.
        names = engine.product_names_in_question(_without(question, allowed), [n for n in other_names if n.lower() not in allowed_lower])
        issues += [f"names {name!r}, which is not in the list of competitors" for name in names if name.lower() not in allowed_lower]
        if _VERSUS.search(question):
            issues.append("sets two products against each other instead of asking for an alternative")
        elif allowed and not _ASKS_FOR_ALTERNATIVE.search(question):
            issues.append("does not ask for an alternative")
    else:
        issues += [f"contains the product name {name!r}" for name in engine.product_names_in_question(question, other_names)]
    return issues


def repeat_of(tier: int, question: str, others: list[str]) -> str | None:
    """The question of `others` that `question` repeats. Tier 1 questions only repeat when meaning and angle are nearly the same."""
    return engine.near_duplicate_of(question, [q for q in others if q.strip()], TIER_1_DUPLICATE_THRESHOLD if tier == 1 else TIER_3_DUPLICATE_THRESHOLD if tier == 3 else None)


def check_tier(tier: int, category_description: str, questions: list[str], brand_terms: list[dict], allowed: list[str], review=None, category_terms=()) -> dict:
    """
    One batch of one tier: right count, the rules above, no repeat of another question, and the model review.
    Returns {tier, right_count, passed, questions: [{question, issues, review}]}.
    """
    review = review or engine._call_deepseek_for_question_review
    entries = [{"question": q, "issues": _tier_issues(tier, q, brand_terms, allowed, category_terms=category_terms)} for q in questions]
    for index, entry in enumerate(entries):
        repeat = repeat_of(tier, entry["question"], questions[:index])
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


def _user_text(tier: int, category_description: str, allowed: list[str]) -> str:
    user = category_description
    if tier == 3:
        names = [plain_name(n) for n in allowed]
        user += "\n\nCOMPETITOR NAMES, in the order to use them\n" + ("\n".join(f"{i}. {n}" for i, n in enumerate(names, start=1)) if names else "(none)")
    return user


def _ask(tier: int, category_description: str, allowed: list[str], feedback=(), examples: dict | None = None, label: str = "CRM") -> list[str]:
    user = _user_text(tier, category_description, allowed)
    if feedback:
        user += "\n\nEARLIER QUESTIONS THAT WERE REFUSED. Write different questions that avoid these problems.\n" + "\n".join(f"- {item}" for item in feedback)
    parsed = engine._post_deepseek_json(_prompt(tier, PER_TIER, examples, label), user)
    found = parsed.get("queries")
    if not isinstance(found, list):
        raise ValueError(f"DeepSeek response missing expected fields: {parsed!r}")
    return [" ".join(q.split()) for q in found if isinstance(q, str) and q.strip()]


def ask_one(
    tier: int, category_description: str, allowed: list[str], others: list[str], refused: list[str], competitor: str | None = None,
    examples: dict | None = None, label: str = "CRM",
) -> str:
    """
    One new question for a tier, different from the other questions of the set and from the ones that were refused. In tier 3,
    `competitor` is the one name the question must be about.
    """
    prompt = _prompt(tier, 1, examples, label).replace("exactly 1 questions", "exactly 1 question").replace("exactly 1 entries", "exactly 1 entry")
    user = _user_text(tier, category_description, [competitor] if (tier == 3 and competitor) else allowed)
    if tier == 3 and competitor:
        user += f"\n\nWrite the question about this one competitor: {plain_name(competitor)}"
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


# -- a draft, one question at a time -------------------------------------------------------------------------------------

DRAFT_SECONDS = 120.0
SLOT_ATTEMPTS = 3
# A call that starts with less time than this left would run past the limit.
MIN_SECONDS_FOR_A_CALL = 5.0


class NothingMade(Exception):
    """Not one question could be made: every try was refused."""


class ServiceDown(Exception):
    """Not one question could be made, and every call to the model failed: the service is not answering. The job is tried again."""


def question_issues(
    tier: int, question: str, kept: list[str], brand_terms: list[dict], groups: dict[str, list[str]], other_names: list[str], used: list[str] = (), category_terms=(),
    own: list[dict] = (),
) -> list[str]:
    """
    Every rule for one question of a set, given the questions already kept (`kept`, of every tier) and, for tier 3, the competitors
    that other questions of the tier already use (`used`). `groups` is the saved list: {main name: [aliases]}.
    """
    allowed = [n for main, aliases in groups.items() for n in (main, *aliases)]
    issues = _tier_issues(tier, question, brand_terms, allowed, other_names, category_terms, own)
    repeat = repeat_of(tier, question, kept)
    if repeat:
        issues.append(f"repeats another question: {repeat!r}")
    if tier == 3 and not any(i.startswith("names ") for i in issues):
        named = named_competitors(question, groups)
        if len(named) > 1:
            issues.append("names more than one competitor")
        elif not named:
            issues.append("does not name a competitor of the list")
        elif named[0] in used:
            issues.append(f"uses a competitor that another question already uses: {named[0]}")
    return issues


def generate_draft(
    category_description: str, brand_terms: list[dict], groups: dict[str, list[str]], ranked: list[str], other_names: list[str],
    ask=None, ask_one_question=None, review=None, progress=None, seconds: float = DRAFT_SECONDS, clock=time.monotonic, category_terms=(),
    own: list[dict] = (),
) -> dict:
    """
    Make the 15 questions of a draft, each tier on its own. Tiers 1 and 2 are asked as a batch of five. Every question is checked on
    its own: one that passes is kept for good, and one that fails is asked for again alone, up to SLOT_ATTEMPTS times, with the
    questions already kept in front of the model so it writes something different. Tier 3 is made one question at a time, each for
    the next competitor of `ranked` (most mentioned first), so the five questions use five different competitors.
    The work stops after `seconds`: the questions that passed are returned, and the places that are still empty hold "" so that a
    person can fill them with "another one". `progress(done)` is called every time a question is kept.
    Returns {questions: 15 texts, tiers, missing: [index], timed_out, refused: [what was refused, with why]}.
    Raises NothingMade when no question could be made at all.
    """
    ask = ask or _ask
    ask_one_question = ask_one_question or ask_one
    review = review or engine._call_deepseek_for_question_review
    started = clock()
    slots: dict[int, list[str]] = {tier: [] for tier in TIERS}
    refused: list[str] = []
    state = {"timed_out": False, "failures": 0, "calls": 0}

    def has_time() -> bool:
        if seconds - (clock() - started) < MIN_SECONDS_FOR_A_CALL:
            state["timed_out"] = True
            return False
        return True

    def kept_all() -> list[str]:
        return [q for tier in TIERS for q in slots[tier]]

    def used_competitors() -> list[str]:
        return [c for q in slots[3] for c in named_competitors(q, groups)]

    def keep(tier: int, question: str) -> None:
        slots[tier].append(question)
        if progress:
            progress(len(kept_all()))

    def judge(tier: int, questions: list[str], competitor: str | None = None) -> list[bool]:
        """Rules first, then one model review of the questions that passed the rules. Keeps the ones that pass, in order."""
        passed = []
        ruled = []
        for question in questions:
            used = used_competitors()
            issues = question_issues(tier, question, kept_all(), brand_terms, groups, other_names, used, category_terms, own)
            if not issues and competitor and competitor not in named_competitors(question, groups):
                issues = [f"does not name the competitor it was written for: {competitor}"]
            if issues:
                refused.append(f"{question} ({'; '.join(issues)})")
                passed.append(False)
            else:
                ruled.append(question)
                passed.append(True)
        verdicts = iter(review(category_description, ruled, system_prompt=_review_prompt(tier)) if ruled and has_time() else [])
        result = []
        accepted_now: list[str] = []
        for question, ok in zip(questions, passed):
            if not ok:
                result.append(False)
                continue
            verdict = next(verdicts, None)
            if verdict is None or not verdict["passes"]:
                refused.append(f"{question} (the review failed it: {verdict['reason'] if verdict else 'no time left'})")
                result.append(False)
                continue
            # A question kept a moment ago in this batch counts as kept for the next one.
            again = repeat_of(tier, question, accepted_now)
            if again:
                refused.append(f"{question} (repeats another question: {again!r})")
                result.append(False)
                continue
            accepted_now.append(question)
            result.append(True)
        return result

    def tried(call):
        """One call to the model. A failure is counted and the work goes on: the slot is filled alone later."""
        state["calls"] += 1
        try:
            return call()
        except providers.ProviderAuthError:
            raise  # a refused key will be refused again: the work stops and says so
        except Exception as error:  # noqa: BLE001 - a provider failure of one call must not end the draft
            state["failures"] += 1
            logger.warning("Question draft: a call failed (%s)", type(error).__name__)
            return None

    # Tiers 1 and 2 as a batch.
    for tier in (1, 2):
        if not has_time():
            break
        raw = tried(lambda tier=tier: ask(tier, category_description, []))
        batch = [sanitize_banned_formatting(q) for q in (raw or [])][:PER_TIER]
        if not batch:
            continue
        reviewed = tried(lambda tier=tier, batch=batch: judge(tier, batch))
        for question, ok in zip(batch, reviewed or []):
            if ok and len(slots[tier]) < PER_TIER:
                keep(tier, question)

    # One question at a time for what is still empty. Tier 3 only ever works one question at a time.
    for tier in TIERS:
        queue = list(ranked) if tier == 3 else []
        while len(slots[tier]) < PER_TIER:
            competitor = None
            if tier == 3:
                taken = used_competitors()
                free = [c for c in queue if c not in taken and c in groups]
                if not free:
                    break
                competitor = free[0]
            made = False
            for _ in range(SLOT_ATTEMPTS):
                if not has_time():
                    break
                question = tried(lambda tier=tier, competitor=competitor: sanitize_banned_formatting(
                    ask_one_question(tier, category_description, list(groups), [q for q in kept_all()], refused[-4:], *([competitor] if competitor else []))))
                if not question:
                    continue
                verdict = tried(lambda tier=tier, question=question, competitor=competitor: judge(tier, [question], competitor))
                if verdict and verdict[0]:
                    keep(tier, question)
                    made = True
                    break
            if not made:
                if tier == 3 and competitor:
                    queue.remove(competitor)  # leave this competitor out, the next question uses the next one
                    continue
                break
            if state["timed_out"]:
                break

    questions = [q for tier in TIERS for q in slots[tier] + [""] * (PER_TIER - len(slots[tier]))]
    if not any(questions):
        if state["calls"] and state["failures"] >= state["calls"]:
            raise ServiceDown("every call failed")
        raise NothingMade("no question passed")
    missing = [i for i, q in enumerate(questions) if not q]
    logger.info("Question draft: %d of %d questions kept, %d model calls, %d failed, timed out: %s", len(questions) - len(missing), len(questions), state["calls"], state["failures"], state["timed_out"])
    return {
        "questions": questions, "tiers": [tier for tier in TIERS for _ in range(PER_TIER)], "missing": missing,
        "timed_out": state["timed_out"], "refused": refused[-10:], "calls": state["calls"], "failed_calls": state["failures"],
    }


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
