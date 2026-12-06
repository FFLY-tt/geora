"""
The candidate competitors of a category: product names found in the AI answers already stored for the category, joined with
the hand written list of known products. A person reviews the candidates before any tier 3 question may use a name
(shared/db/repositories/competitor_lists.py).

The model only reads answers and lists the products they recommend. Every name it gives must appear in the answers, and the number
of answers that name it is counted here, not by the model. The call is fixed (one prompt, temperature 0) and its result is cached.
"""

import logging

import requests

from diagnosis.engines import citation_engine as engine
from diagnosis.engines import tiered_questions
from diagnosis.engines._judgment_cache import get_cached_judgment, make_judgment_cache_key, save_judgment
from shared.config import settings
from shared.db.repositories import competitor_lists
from shared.db.repositories import question_sets as question_set_repo
from shared.db.repositories import categories

logger = logging.getLogger(__name__)

METHOD_VERSION = "v1"
NAMESPACE = "competitor_candidates"
MAX_ANSWERS = 20
MAX_ANSWER_CHARS = 1500
MAX_NAME_CHARS = 60

_PROMPT = """
You are a B2B market research analyst. You will be given a short description of a product category and a numbered list of answers
that an AI assistant gave to buyers in this category.

List the products or services that these answers recommend or compare as options a buyer could choose in this category.
Write each name exactly as it appears in the answers. Do not list the category itself, a general kind of tool, a standard,
a law, an operating system, or a company that is only an example of a customer. Do not invent names that are not in the answers.

Respond with ONLY a JSON object, no other text, in this exact shape:
{"products": ["<name 1>", "<name 2>"]}
""".strip()


SUGGEST_VERSION = "s1"
SUGGEST_NAMESPACE = "competitor_suggestions"
MAX_REASON_CHARS = 40

_SUGGEST_PROMPT = """
You help a founder check a list of product names. You are given a short description of a product category and a numbered list of
names that AI answers mentioned in this category.

For every name decide two things.
1. direct_competitor: true when the name is a product or service that a buyer in THIS category could choose instead of the others.
   false for a tool of another kind (for example a code editor in a category of project management software), a general kind of
   tool, a standard, a company that is only an example of a customer, or a part of another product.
2. same_as: when the name is only another way of writing ANOTHER name of the list (for example "Jira Software" and "Jira"), the
   exact other name from the list. Otherwise null. Never point a name to itself.
When direct_competitor is false, give "reason": one short sentence in simple Chinese (at most 30 characters, no brackets, no dashes)
that says why, for example "这是写代码的工具，不是产品管理软件". When it is true the reason is an empty string.

Respond with ONLY a JSON object, no other text, in this exact shape:
{"names": [{"name": "<name exactly as in the list>", "direct_competitor": true, "same_as": null, "reason": ""}]}
""".strip()


def _ask_suggestions(description: str, names: list[str]) -> dict[str, dict]:
    """One fixed call (temperature 0, cached) for all the new names. Returns {name: {direct, reason, same_as}} for names of the list."""
    numbered = "\n".join(f"{i}. {name}" for i, name in enumerate(names, start=1))
    user = f"CATEGORY\n{description}\n\nNAMES\n{numbered}"
    key = make_judgment_cache_key(SUGGEST_NAMESPACE, SUGGEST_VERSION, settings.deepseek_model, f"{_SUGGEST_PROMPT}\x1e{user}")
    cached = get_cached_judgment(SUGGEST_NAMESPACE, key)
    reply = cached if cached is not None else engine._post_deepseek_json(_SUGGEST_PROMPT, user)
    if cached is None:
        save_judgment(SUGGEST_NAMESPACE, key, reply)
    by_lower = {n.lower(): n for n in names}
    found: dict[str, dict] = {}
    for entry in reply.get("names") if isinstance(reply.get("names"), list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or entry["name"].lower() not in by_lower:
            continue
        name = by_lower[entry["name"].lower()]
        target = entry.get("same_as")
        same_as = by_lower.get(target.lower()) if isinstance(target, str) else None
        if same_as == name:
            same_as = None
        direct = entry.get("direct_competitor") is not False
        reason = " ".join(str(entry.get("reason") or "").split())[:MAX_REASON_CHARS]
        found[name] = {"direct": direct, "same_as": same_as, "reason": "" if direct else (reason or "AI 觉得它不是这个行业的直接竞品"), "method_version": SUGGEST_VERSION}
    return found


def suggest(description: str, ranked: list[dict], known: list[dict]) -> dict[str, dict]:
    """
    Suggestions for the names of `ranked` that have none yet in `known` (the candidates stored before). A name that was suggested
    before keeps its old suggestion, so a repeat of the search never moves what the person already looked at. A name that is the
    other way of writing another one points to the one with more mentions, and a name never points to a name that points away.
    A model that is down gives no suggestion and does not stop the search.
    """
    have = {c["name"].lower() for c in known if c.get("suggestion")}
    new = [c["name"] for c in ranked if c["name"].lower() not in have]
    if not new:
        return {}
    try:
        found = _ask_suggestions(description, new)
    except (requests.RequestException, ValueError) as error:
        logger.warning("Competitor suggestions could not be made (%s)", type(error).__name__)
        return {}
    order = {c["name"]: i for i, c in enumerate(ranked)}
    pointing: set[str] = set()
    for name in sorted(found, key=lambda n: -order.get(n, 0)):  # the name with fewer mentions points first
        target = found[name]["same_as"]
        if target and (target in pointing or target not in order or order[target] > order[name]):
            found[name]["same_as"] = None
        elif target:
            pointing.add(name)
    return found


def _clean(names) -> list[str]:
    found: list[str] = []
    for name in names if isinstance(names, list) else []:
        if not isinstance(name, str):
            continue
        name = " ".join(name.split())
        if name and len(name) <= MAX_NAME_CHARS and name.lower() not in {n.lower() for n in found}:
            found.append(name)
    return found


def _ask_model(description: str, answers: list[str]) -> list[str]:
    numbered = "\n\n".join(f"{i}. {answer[:MAX_ANSWER_CHARS]}" for i, answer in enumerate(answers[:MAX_ANSWERS], start=1))
    user = f"CATEGORY\n{description}\n\nANSWERS\n{numbered}"
    key = make_judgment_cache_key(NAMESPACE, METHOD_VERSION, settings.deepseek_model, f"{_PROMPT}\x1e{user}")
    cached = get_cached_judgment(NAMESPACE, key)
    if cached is not None:
        return _clean(cached.get("products"))
    parsed = engine._post_deepseek_json(_PROMPT, user)
    products = _clean(parsed.get("products"))
    save_judgment(NAMESPACE, key, {"products": products, "method_version": METHOD_VERSION})
    return products


def extract(category_id: str) -> dict:
    """
    Find the candidate names for a category and store them. Returns the stored record. A repeat with the same answers
    gives the same names and calls no model. Names that a person already added or kept stay.
    """
    record = question_set_repo.get_category(category_id)
    if record is None:
        raise KeyError(category_id)
    companies = categories.list_real_assignments_in_category(category_id)
    answers = tiered_questions.category_answers([c["domain"] for c in companies])
    found = _ask_model(record["category_description"], answers) if answers else []
    known = engine.KNOWN_PRODUCT_NAMES.get(category_id, [])

    candidates: dict[str, dict] = {}
    for source, names in (("answers", found), ("known list", known)):
        for name in names:
            if any(tiered_questions._is_company(name, term) for term in companies):
                continue
            answer_ids = [i for i, answer in enumerate(answers) if engine._product_name_in_text(name, answer)]
            mentions = len(answer_ids)
            if source == "answers" and mentions == 0:
                continue  # a name the model gave that no answer contains is not trusted
            entry = candidates.setdefault(name.lower(), {"name": name, "sources": [], "mentions": mentions, "answer_ids": answer_ids})
            if source not in entry["sources"]:
                entry["sources"].append(source)
    ranked = sorted(candidates.values(), key=lambda c: (-c["mentions"], c["name"].lower()))
    logger.info("Category %s: %d candidate competitors from %d answers", category_id, len(ranked), len(answers))
    before = competitor_lists.get(category_id)
    hints = suggest(record["category_description"], ranked, before["candidates"] if before else [])
    log = None if not hints else {
        "method_version": SUGGEST_VERSION, "names": len(hints), "not_direct": sorted(n for n, h in hints.items() if not h["direct"]),
        "same_as": {n: h["same_as"] for n, h in hints.items() if h["same_as"]},
    }
    entries = [{**c, "source": "+".join(c["sources"]), **({"suggestion": hints[c["name"]]} if c["name"] in hints else {})} for c in ranked]
    stored = competitor_lists.save_candidates(category_id, entries, METHOD_VERSION, log)
    return {**stored, "answers_read": len(answers)}
