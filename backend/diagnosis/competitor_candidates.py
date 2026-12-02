"""
The candidate competitors of a category: product names found in the AI answers already stored for the category, joined with
the hand written list of known products. A person reviews the candidates before any tier 3 question may use a name
(shared/db/repositories/competitor_lists.py).

The model only reads answers and lists the products they recommend. Every name it gives must appear in the answers, and the number
of answers that name it is counted here, not by the model. The call is fixed (one prompt, temperature 0) and its result is cached.
"""

import logging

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
    companies = categories.list_assignments_in_category(category_id)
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
    stored = competitor_lists.save_candidates(category_id, [{**c, "source": "+".join(c["sources"])} for c in ranked], METHOD_VERSION)
    return {**stored, "answers_read": len(answers)}
