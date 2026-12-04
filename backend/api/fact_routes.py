"""
Routes of the fact library and the brand voice of a workspace, and the check of a draft against the facts.

There is no login yet (T4.1). Until then these routes only work with the header X-Admin-Token equal to ADMIN_TOKEN
in the environment. Without ADMIN_TOKEN they answer 503, so a new install is closed by default. The front end form
comes with the approval page (T2.5).
"""

import asyncio
import logging
import secrets

from api.admin_text import AdminRoute
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from agent import fact_check
from shared.config import settings
from shared.db.models import Workspace
from shared.db.repositories import facts
from shared.db.session import session_scope
from shared import providers

logger = logging.getLogger(__name__)


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    expected = settings.admin_token_value()
    if not expected:
        raise HTTPException(status_code=503, detail="This is not turned on.")
    if not x_admin_token or not secrets.compare_digest(x_admin_token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="The admin token is wrong.")


router = APIRouter(prefix="/api/admin/workspaces/{workspace_id}", dependencies=[Depends(require_admin)], route_class=AdminRoute)


def _workspace_exists(workspace_id: int) -> bool:
    with session_scope() as session:
        return session.get(Workspace, workspace_id) is not None


async def _need_workspace(workspace_id: int) -> None:
    if not await asyncio.to_thread(_workspace_exists, workspace_id):
        raise HTTPException(status_code=404, detail="We could not find this workspace.")


class FactBody(BaseModel):
    value: str = Field(..., max_length=2000)
    source: str = Field(..., max_length=500)
    added_by: str = Field(..., max_length=200)


class VoiceBody(BaseModel):
    tone: str = Field("", max_length=1000)
    use_words: list[str] = Field(default_factory=list, max_length=100)
    avoid_words: list[str] = Field(default_factory=list, max_length=100)
    example: str = Field("", max_length=5000)


class CheckBody(BaseModel):
    text: str = Field(..., max_length=fact_check.MAX_TEXT_CHARS)


def _fact_json(fact: facts.Fact) -> dict:
    return {"field": fact.field, "value": fact.value, "source": fact.source, "checked_at": fact.checked_at.isoformat(), "added_by": fact.added_by}


def _voice_json(voice: facts.Voice) -> dict:
    return {"tone": voice.tone, "use_words": voice.use_words, "avoid_words": voice.avoid_words, "example": voice.example}


@router.get("/facts")
async def list_facts(workspace_id: int) -> dict:
    await _need_workspace(workspace_id)
    found = await asyncio.to_thread(facts.list_facts, workspace_id)
    return {"facts": [_fact_json(f) for f in found]}


@router.put("/facts/{field}")
async def put_fact(workspace_id: int, field: str, body: FactBody) -> dict:
    await _need_workspace(workspace_id)
    try:
        fact, created = await asyncio.to_thread(facts.put_fact, workspace_id, field, body.value, body.source, body.added_by)
    except facts.FactInvalid as error:
        raise HTTPException(status_code=422, detail=str(error))
    logger.info("Workspace %s: fact %s %s", workspace_id, fact.field, "added" if created else "changed")
    return _fact_json(fact)


@router.delete("/facts/{field}")
async def delete_fact(workspace_id: int, field: str) -> dict:
    await _need_workspace(workspace_id)
    if not await asyncio.to_thread(facts.delete_fact, workspace_id, field):
        raise HTTPException(status_code=404, detail="We could not find this fact.")
    logger.info("Workspace %s: fact %s removed", workspace_id, field)
    return {"removed": field}


@router.get("/brand-voice")
async def read_voice(workspace_id: int) -> dict:
    await _need_workspace(workspace_id)
    voice = await asyncio.to_thread(facts.get_voice, workspace_id)
    if voice is None:
        raise HTTPException(status_code=404, detail="This workspace has no brand voice yet.")
    return _voice_json(voice)


@router.put("/brand-voice")
async def put_voice(workspace_id: int, body: VoiceBody) -> dict:
    await _need_workspace(workspace_id)
    try:
        voice = await asyncio.to_thread(facts.put_voice, workspace_id, body.tone, body.use_words, body.avoid_words, body.example)
    except facts.FactInvalid as error:
        raise HTTPException(status_code=422, detail=str(error))
    return _voice_json(voice)


@router.post("/fact-check")
async def check_text(workspace_id: int, body: CheckBody) -> dict:
    """Find the claims of a draft that no fact of the workspace supports."""
    await _need_workspace(workspace_id)
    try:
        return await asyncio.to_thread(fact_check.check_claims, workspace_id, body.text)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error))
    except providers.WorkspaceCapExceeded:
        raise HTTPException(status_code=429, detail="This workspace has used its monthly spending limit.")
    except providers.ProviderAuthError:
        raise HTTPException(status_code=503, detail="A service we need is not available right now.")
