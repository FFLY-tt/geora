"""
Routes that were the agent service: POST /api/technical-package and POST /api/answer-capsules.

They are two separate routes instead of one combined endpoint:
technical_package_engine is pure rule-based generation with no external-API
failure mode, while answer_capsule_engine calls DeepSeek per question and can
be slow or fail. Splitting them means a bad day for the LLM-backed capsule work
never blocks the fast, always-available technical package, and the frontend can
show each its own loading state instead of one request gating both.
The app, CORS and the error handlers are in api/main.py.

Both routes can cost money, so they are for a signed in owner (api/auth.py) and name the workspace they work for
(?workspace_id=). A new run takes one place of the day of that workspace and one of the day of all workspaces
(AGENT_TOOL_PER_WORKSPACE_PER_DAY, AGENT_TOOL_TOTAL_PER_DAY). An answer that is stored costs nothing and takes no place. The calls are
counted for the workspace: its monthly cap and the daily limit of each provider apply.
"""

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException

from agent.answer_capsule_engine import generate_answer_capsules
from agent.cache_store import get_cached, save_cached
from agent.models import (
    AnswerCapsuleRequest,
    AnswerCapsuleResponse,
    TechnicalPackageRequest,
    TechnicalPackageResponse,
)
from agent.technical_package_engine import generate_technical_package
from api.auth import require_admin
from shared import outbound_http, providers
from shared.config import settings
from shared.db.models import Workspace
from shared.db.repositories import usage
from shared.db.session import session_scope

logger = logging.getLogger(__name__)

TECHNICAL_PACKAGE_CACHE = "technical_package"
ANSWER_CAPSULE_CACHE = "answer_capsules"

SCOPE_WORKSPACE = "agent_tool_workspace"
SCOPE_TOTAL = "agent_tool_total"
LIMIT_MESSAGE = "This tool has reached its limit for today. Please try again tomorrow."

router = APIRouter(dependencies=[Depends(require_admin)])


def _workspace_exists(workspace_id: int) -> bool:
    with session_scope() as session:
        return session.get(Workspace, workspace_id) is not None


def take_places(workspace_id: int) -> None:
    """One place of the workspace and one of the total for today, or 429. A place taken from the workspace is given back when the total is full."""
    if not usage.consume(SCOPE_WORKSPACE, str(workspace_id), settings.agent_tool_per_workspace_per_day):
        logger.info("Workspace %s: agent tool refused, the workspace used its places today", workspace_id)
        raise HTTPException(status_code=429, detail=LIMIT_MESSAGE)
    if not usage.consume(SCOPE_TOTAL, "all", settings.agent_tool_total_per_day):
        usage.release(SCOPE_WORKSPACE, str(workspace_id))
        logger.warning("Agent tool refused: the total of today is used up")
        raise HTTPException(status_code=429, detail=LIMIT_MESSAGE)


def give_back_places(workspace_id: int) -> None:
    """Give back the two places taken by take_places, for a request that turned out to need no new work."""
    usage.release(SCOPE_WORKSPACE, str(workspace_id))
    usage.release(SCOPE_TOTAL, "all")


async def _need_workspace(workspace_id: int) -> None:
    if not await asyncio.to_thread(_workspace_exists, workspace_id):
        raise HTTPException(status_code=404, detail="We could not find this workspace.")


async def _guarded(workspace_id: int, work, *args):
    """Run `work` for the workspace after the checks. A run that fails keeps its places: its paid calls may have been made already."""
    await _need_workspace(workspace_id)
    await asyncio.to_thread(take_places, workspace_id)
    with providers.workspace_scope(workspace_id):
        return await asyncio.to_thread(work, *args)


@router.post("/api/technical-package", response_model=TechnicalPackageResponse)
async def technical_package(request: TechnicalPackageRequest, workspace_id: int) -> TechnicalPackageResponse:
    """
    Pure rule-based JSON-LD, llms.txt, and robots.txt suggestions for a
    domain. No LLM call anywhere in this path, so this stays fast and
    has no AI-API failure mode. Cached per domain for 24 hours,
    independent of /api/answer-capsules's cache.
    """
    outbound_http.set_run_id()
    await _need_workspace(workspace_id)
    cached = await asyncio.to_thread(get_cached, TECHNICAL_PACKAGE_CACHE, request.domain)
    if cached:
        return TechnicalPackageResponse(**cached)

    package = await _guarded(workspace_id, generate_technical_package, request.domain, request.company_name)
    result = {"domain": request.domain, "company_name": request.company_name, **package}
    cached_entry = await asyncio.to_thread(save_cached, TECHNICAL_PACKAGE_CACHE, request.domain, result)
    return TechnicalPackageResponse(**cached_entry)


@router.post("/api/answer-capsules", response_model=AnswerCapsuleResponse)
async def answer_capsules(request: AnswerCapsuleRequest, workspace_id: int) -> AnswerCapsuleResponse:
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
    await _need_workspace(workspace_id)
    cached = await asyncio.to_thread(get_cached, ANSWER_CAPSULE_CACHE, request.domain)
    if cached:
        return AnswerCapsuleResponse(**cached)

    capsule_result = await _guarded(workspace_id, generate_answer_capsules, request.domain, request.company_name, request.questions)
    result = {"domain": request.domain, "company_name": request.company_name, **capsule_result}
    cached_entry = await asyncio.to_thread(save_cached, ANSWER_CAPSULE_CACHE, request.domain, result)
    return AnswerCapsuleResponse(**cached_entry)
