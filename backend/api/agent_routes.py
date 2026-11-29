"""
Routes that were the agent service: POST /api/technical-package and POST /api/answer-capsules.

They are two separate routes instead of one combined endpoint:
technical_package_engine is pure rule-based generation with no external-API
failure mode, while answer_capsule_engine calls DeepSeek per question and can
be slow or fail. Splitting them means a bad day for the LLM-backed capsule work
never blocks the fast, always-available technical package, and the frontend can
show each its own loading state instead of one request gating both.
The app, CORS and the error handlers are in api/main.py.
"""

import asyncio

from fastapi import APIRouter

from agent.answer_capsule_engine import generate_answer_capsules
from agent.cache_store import get_cached, save_cached
from agent.models import (
    AnswerCapsuleRequest,
    AnswerCapsuleResponse,
    TechnicalPackageRequest,
    TechnicalPackageResponse,
)
from agent.technical_package_engine import generate_technical_package
from shared import outbound_http

TECHNICAL_PACKAGE_CACHE = "technical_package"
ANSWER_CAPSULE_CACHE = "answer_capsules"

router = APIRouter()


@router.post("/api/technical-package", response_model=TechnicalPackageResponse)
async def technical_package(request: TechnicalPackageRequest) -> TechnicalPackageResponse:
    """
    Pure rule-based JSON-LD, llms.txt, and robots.txt suggestions for a
    domain. No LLM call anywhere in this path, so this stays fast and
    has no AI-API failure mode. Cached per domain for 24 hours,
    independent of /api/answer-capsules's cache.
    """
    outbound_http.set_run_id()
    cached = await asyncio.to_thread(get_cached, TECHNICAL_PACKAGE_CACHE, request.domain)
    if cached:
        return TechnicalPackageResponse(**cached)

    package = await asyncio.to_thread(generate_technical_package, request.domain, request.company_name)
    result = {"domain": request.domain, "company_name": request.company_name, **package}
    cached_entry = await asyncio.to_thread(save_cached, TECHNICAL_PACKAGE_CACHE, request.domain, result)
    return TechnicalPackageResponse(**cached_entry)


@router.post("/api/answer-capsules", response_model=AnswerCapsuleResponse)
async def answer_capsules(request: AnswerCapsuleRequest) -> AnswerCapsuleResponse:
    """
    LLM-backed Answer Capsule generation: one self-contained answer
    paragraph per brand-free customer question, or confirmation the site
    already has one. Slower than /api/technical-package and has a real
    external-API failure mode, which is why it is a separate endpoint.
    A single question failing never fails the whole request — see
    answer_capsule_engine.generate_answer_capsules. Cached per domain
    for 24 hours, independent of /api/technical-package's cache.
    """
    outbound_http.set_run_id()
    cached = await asyncio.to_thread(get_cached, ANSWER_CAPSULE_CACHE, request.domain)
    if cached:
        return AnswerCapsuleResponse(**cached)

    capsule_result = await asyncio.to_thread(
        generate_answer_capsules, request.domain, request.company_name, request.questions
    )
    result = {"domain": request.domain, "company_name": request.company_name, **capsule_result}
    cached_entry = await asyncio.to_thread(save_cached, ANSWER_CAPSULE_CACHE, request.domain, result)
    return AnswerCapsuleResponse(**cached_entry)
