"""
Fact check of a draft: which specific claims about the product have no fact behind them.

A claim is a concrete, checkable statement about the product: a price, a feature, an integration, a number of customers.
Opinions and general advice are not claims. The check has two model calls, both with a fixed prompt and temperature 0:

1. Extract the claims of the text, each with the exact words of the text it comes from.
2. Judge each claim against the fact library of the workspace: supported, conflicts (a fact says something else) or
   not_found (no fact covers it).

The code checks what the model says: a claim whose quote is not in the text is dropped, and a claim is only supported
when it names a field that exists in the library. A claim that cannot be shown to be supported is flagged. A failure of
a call raises: it never turns into "all supported". The result carries the method version and is stored as a judgment
under a key made of the version, the model, the text and the facts, so the same text against the same facts gives the
same answer. This is the check behind R1: nothing is published as a fact that was not verified.
"""

import hashlib
import json
import logging

from agent.fact_engine import _parse_json_object
from diagnosis.engines._judgment_cache import get_cached_judgment, make_judgment_cache_key, save_judgment
from shared import providers
from shared.config import settings
from shared.db.repositories import facts as facts_repo

logger = logging.getLogger(__name__)

METHOD_VERSION = "v1"
NAMESPACE = "claim_check"
CLAIM_KINDS = ("price", "feature", "integration", "customer_count", "other")
VERDICTS = ("supported", "conflicts", "not_found")
MAX_TEXT_CHARS = 20000
MAX_CLAIMS = 40

_EXTRACT_PROMPT = f"""You read a draft written for a software company. List the specific claims the draft makes about the
company's own product that could be checked against facts: prices and plans, features, integrations, numbers of
customers or users, results, certificates, dates and places.
Do not list opinions, general advice, claims about other companies, or marketing words with no fact in them.
For each claim give "claim" (the claim in one short sentence), "kind" (one of {", ".join(CLAIM_KINDS)}) and "quote":
the exact words from the draft, copied letter for letter.
Answer with one JSON object only: {{"claims": [{{"claim": "...", "kind": "...", "quote": "..."}}]}}.
If the draft has no such claim, answer {{"claims": []}}."""

_JUDGE_PROMPT = f"""You get FACTS about a product, each with a field name, and CLAIMS from a draft, each with a number.
For each claim decide: "supported" when one fact says the same thing, "conflicts" when a fact says something different,
"not_found" when no fact covers the claim. A claim is never supported by general knowledge, only by a fact that is given.
Give "fact_field": the field of the fact you used (null for not_found) and "reason": one short plain sentence.
Answer with one JSON object only:
{{"verdicts": [{{"id": <claim number>, "verdict": "<{'|'.join(VERDICTS)}>", "fact_field": "<field or null>", "reason": "..."}}]}}"""


def _squash(text: str) -> str:
    return " ".join(text.split()).lower()


def _ask(system: str, user: str) -> dict:
    payload = {
        "model": settings.deepseek_model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0,
        # Reading a whole draft does not need long reasoning, and reasoning is what made the call slow.
        "thinking": {"type": "disabled"},
    }
    response = providers.deepseek_chat(payload, purpose="judgment")
    response.raise_for_status()
    return _parse_json_object(response.json()["choices"][0]["message"]["content"])


def extract_claims(text: str) -> tuple[list[dict], int]:
    """(claims whose quote is really in the text, how many the model gave that were dropped)."""
    reply = _ask(_EXTRACT_PROMPT, f"DRAFT:\n{text}")
    raw = reply.get("claims")
    if not isinstance(raw, list):
        raise ValueError("The claim list is missing from the reply")
    haystack = _squash(text)
    kept, dropped = [], 0
    for item in raw[:MAX_CLAIMS]:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k].strip() for k in ("claim", "quote")):
            dropped += 1
            continue
        if _squash(item["quote"]) not in haystack:
            dropped += 1
            continue
        kind = item.get("kind") if item.get("kind") in CLAIM_KINDS else "other"
        kept.append({"claim": " ".join(item["claim"].split()), "kind": kind, "quote": " ".join(item["quote"].split())})
    return kept, dropped + max(0, len(raw) - MAX_CLAIMS)


def judge_claims(claims: list[dict], facts: list[facts_repo.Fact]) -> list[dict]:
    """The claims with a verdict each. With no fact in the library nothing is supported, and the model is not asked."""
    by_field = {fact.field: fact for fact in facts}
    if not claims or not by_field:
        return [{**c, "verdict": "not_found", "fact_field": None, "reason": "There is no fact in the library about this."} for c in claims]
    fact_lines = "\n".join(f"- {f.field}: {f.value}" for f in facts)
    claim_lines = "\n".join(f"{i}. {c['claim']}" for i, c in enumerate(claims))
    reply = _ask(_JUDGE_PROMPT, f"FACTS:\n{fact_lines}\n\nCLAIMS:\n{claim_lines}")
    given = {v.get("id"): v for v in reply.get("verdicts") or [] if isinstance(v, dict)}
    judged = []
    for index, claim in enumerate(claims):
        item = given.get(index) or {}
        verdict, field = item.get("verdict"), item.get("fact_field")
        reason = " ".join(str(item.get("reason") or "").split())[:240]
        if verdict not in VERDICTS or (verdict != "not_found" and field not in by_field):
            # An answer we cannot trust is not a pass.
            verdict, field, reason = "not_found", None, "The check could not link this claim to a fact."
        if verdict == "not_found":
            field = None
        judged.append({**claim, "verdict": verdict, "fact_field": field, "reason": reason or "No reason was given."})
    return judged


def _facts_signature(facts: list[facts_repo.Fact]) -> str:
    return hashlib.sha256(json.dumps([[f.field, f.value] for f in facts], ensure_ascii=False).encode()).hexdigest()


def check_claims(workspace_id: int, text: str) -> dict:
    """
    Check a draft against the facts of a workspace. Returns {method_version, facts_used, claims, flagged, dropped_claims}.
    `flagged` is the claims that are not supported. The model calls count against the workspace's monthly cap.
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("There is no text to check")
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"The text is longer than {MAX_TEXT_CHARS} characters")
    facts = facts_repo.list_facts(workspace_id)
    key = make_judgment_cache_key(NAMESPACE, METHOD_VERSION, settings.deepseek_model, f"{_facts_signature(facts)}\x1e{text}")
    cached = get_cached_judgment(NAMESPACE, key)
    if cached is not None:
        return cached
    with providers.workspace_scope(workspace_id):
        claims, dropped = extract_claims(text)
        judged = judge_claims(claims, facts)
    result = {
        "method_version": METHOD_VERSION,
        "facts_used": len(facts),
        "claims": judged,
        "flagged": [c for c in judged if c["verdict"] != "supported"],
        "dropped_claims": dropped,
    }
    save_judgment(NAMESPACE, key, result)
    logger.info("Fact check for workspace %s: %d claims, %d flagged, %d dropped", workspace_id, len(judged), len(result["flagged"]), dropped)
    return result
