"""
The brand check of a workspace: how AI describes and judges the customer, and whether it is right.

Three fixed questions name the customer (the only place a question may name them), each asked once to the same answer engine as paid
tracking. For the answers it does three things:
  1. takes the concrete claims about the customer and compares them with the fact library (the same check as a draft: agent/fact_check.py,
     DeepSeek, fixed prompt, temperature 0): consistent, contradicts, or not in the library;
  2. judges the overall tone of the answers: positive, neutral or negative (DeepSeek, fixed prompt, temperature 0);
  3. lists the pages the answers used.
The result is stored in brand_checks and nowhere else. It is never part of a rate, a baseline or a trend: this module does not
use the tracking tables and no tracking code uses this module (a test checks both).
"""

import logging
import threading
from decimal import Decimal

from agent import fact_check
from agent.fact_engine import _parse_json_object
from diagnosis.engines import citation_engine as engine
from shared import outbound_http, providers
from shared.config import settings
from shared.db.repositories import api_calls

logger = logging.getLogger(__name__)

QUESTIONS = (
    "What is {brand} and who is it for?",
    "What are the pros and cons of {brand}?",
    "How much does {brand} cost and what plans does it have?",
)
TONES = ("positive", "neutral", "negative")
VERDICT_NAMES = {"supported": "consistent", "conflicts": "contradicts", "not_found": "not_in_library"}
MAX_ANSWER_CHARS = 12000
MAX_CITATIONS = 30
# The most calls one check may make: 3 answers, 3 claim lists, 3 comparisons, 1 tone, and a little room.
MAX_CALLS = 14

_TONE_PROMPT = """You read three answers that an AI assistant gave about one company. Judge how the answers speak about the company as a whole.
"positive": the company is described as a good choice, with few or mild limits. "negative": the answers warn against it or stress
serious problems. "neutral": a balanced description, or only facts. Judge only what the answers say, not what you know.
Give "reason": one plain sentence, in simple words, without brackets, dashes or slashes.
Answer with one JSON object only: {"tone": "positive|neutral|negative", "reason": "..."}"""


REASON_TOO_MANY_CALLS = "This brand check already made as many calls as one check may make. Please try again later."


class Stopping(Exception):
    """The worker was asked to stop. The check goes back to the queue."""


class CheckFailed(Exception):
    """The check cannot succeed and must not be tried again. `reason` is one plain sentence."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _answer_of(raw: dict) -> tuple[str, list[str], str]:
    choices = raw.get("choices") or []
    text = (choices[0].get("message", {}).get("content", "") if choices else "") or ""
    citations = [c for c in (raw.get("citations") or []) if isinstance(c, str)][:MAX_CITATIONS]
    return text[:MAX_ANSWER_CHARS], citations, raw.get("model_version") or raw.get("model") or ""


def judge_tone(brand: str, answers: list[str]) -> tuple[str, str]:
    """(tone, one sentence). A reply that is not one of the three tones is an error: it never becomes "neutral" by itself."""
    body = "\n\n".join(f"ANSWER {i}:\n{text}" for i, text in enumerate(answers, start=1))
    payload = {
        "model": settings.deepseek_model,
        "messages": [{"role": "system", "content": _TONE_PROMPT}, {"role": "user", "content": f"COMPANY: {brand}\n\n{body}"}],
        "temperature": 0,
        "thinking": {"type": "disabled"},
    }
    response = providers.deepseek_chat(payload, purpose="judgment")
    response.raise_for_status()
    reply = _parse_json_object(response.json()["choices"][0]["message"]["content"])
    tone = reply.get("tone")
    if tone not in TONES:
        raise ValueError(f"The tone is missing from the reply: {reply!r}")
    return tone, " ".join(str(reply.get("reason") or "").split())[:300]


def run(check_id: str, workspace_id: int, brand: str, stop: threading.Event, ask=None) -> dict:
    """
    Do the check. Returns {engine, answers, tone, tone_reason, cost_usd, calls}. Raises Stopping, CheckFailed or a provider error (the worker
    tries again). `ask(question)` returns the raw answer of the engine and can be replaced in tests.
    """
    ask = ask or engine._call_answer_engine
    outbound_http.set_run_id(check_id)
    logger.info("Brand check %s: started for workspace %s", check_id, workspace_id)
    answers = []
    with providers.workspace_scope(workspace_id):
        for template in QUESTIONS:
            if stop.is_set():
                raise Stopping()
            # The calls of earlier tries of this check count too, so a retry cannot double the bill of one check.
            if api_calls.run_cost(check_id)[1] >= MAX_CALLS:
                raise CheckFailed(REASON_TOO_MANY_CALLS)
            question = template.format(brand=brand)
            text, citations, model_version = _answer_of(ask(question))
            if not text.strip():
                raise CheckFailed("The engine gave an empty answer. Please try again later.")
            claims, _dropped = fact_check.extract_claims(f"AI answer about {brand}:\n{text}")
            facts = fact_check.facts_repo.list_facts(workspace_id)
            judged = fact_check.judge_claims(claims, facts)
            answers.append({
                "question": question, "answer_text": text, "citations": citations, "model_version": model_version,
                "claims": [
                    {"claim": c["claim"], "quote": c["quote"], "verdict": VERDICT_NAMES[c["verdict"]], "fact_field": c["fact_field"], "reason": c["reason"]}
                    for c in judged
                ],
            })
            logger.info("Brand check %s: question %d done, %d claims", check_id, len(answers), len(judged))
        if stop.is_set():
            raise Stopping()
        tone, reason = judge_tone(brand, [a["answer_text"] for a in answers])
    cost, calls = api_calls.run_cost(check_id)
    if calls > MAX_CALLS:
        logger.warning("Brand check %s: %d calls, more than the %d expected", check_id, calls, MAX_CALLS)
    logger.info("Brand check %s: done, tone %s, %d calls, cost %s", check_id, tone, calls, cost)
    return {"engine": settings.answer_engine, "answers": answers, "tone": tone, "tone_reason": reason, "cost_usd": Decimal(cost), "calls": calls}
