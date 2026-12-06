"""
Routes of the question set review page: the competitor list of a category and the draft of its next question set.
Admin only, like the other pages of /admin. Nothing here changes a version the free diagnosis uses until a person approves a draft.
"""

import asyncio
import logging

import requests
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.admin_text import AdminRoute
from api.fact_routes import require_admin
from diagnosis import competitor_candidates, question_review
from shared import providers
from shared.db.repositories import competitor_lists, jobs
from shared.db.repositories import question_draft_jobs as draft_jobs
from shared.db.repositories import question_sets as repo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/question-sets", dependencies=[Depends(require_admin)], route_class=AdminRoute)

NOT_REVIEWED = "The list of competitors has not been reviewed yet. Please review it first."
OLD_DRAFT = "Someone changed this draft. Please reload the page and look again."
NO_DRAFT = "This category has no draft."
UNAVAILABLE = "A service we need is not available right now. Please try again later."


class MergedNames(BaseModel):
    name: str = Field(..., max_length=200)
    aliases: list[str] = Field(default_factory=list, max_length=20)


class CompetitorsBody(BaseModel):
    merged: list[MergedNames] | None = Field(None, max_length=100)
    selected: list[str] = Field(default_factory=list, max_length=200)
    added: list[str] = Field(default_factory=list, max_length=50)
    removed: list[str] = Field(default_factory=list, max_length=200)
    reviewer: str = Field("admin", max_length=200)


class TermsBody(BaseModel):
    text: str = Field(..., max_length=1000)
    actor: str = Field("admin", max_length=200)


class WhoBody(BaseModel):
    actor: str = Field("admin", max_length=200)


class ChangeBody(WhoBody):
    revision: int = Field(..., ge=0)


class EditBody(ChangeBody):
    text: str = Field(..., max_length=2000)


class PasteBody(WhoBody):
    text: str = Field(..., max_length=10000)
    # The revision of the draft the page shows, when the pasted questions are to take its place.
    revision: int | None = Field(None, ge=0)


def _job_view(job: draft_jobs.DraftJobView | None) -> dict | None:
    """What the page shows about the work of a draft: how far it is, and the plain sentence when it failed."""
    if job is None:
        return None
    return {
        "id": job.id, "kind": job.kind, "status": job.status, "done": job.done, "total": job.total,
        "error": job.error_reason, "result": job.result, "created_at": job.created_at.isoformat(),
    }


def _need_category(category_id: str) -> dict:
    record = repo.get_category(category_id)
    if record is None:
        raise HTTPException(status_code=404, detail="We could not find this category.")
    return record


def _problems(error: Exception) -> HTTPException:
    """The plain answer for the errors the review code can raise."""
    if isinstance(error, competitor_lists.NotApproved):
        return HTTPException(status_code=409, detail=NOT_REVIEWED)
    if isinstance(error, repo.DraftExists):
        return HTTPException(status_code=409, detail="This category already has a draft. Approve it or throw it away first.")
    if isinstance(error, repo.NoDraft):
        return HTTPException(status_code=404, detail=NO_DRAFT)
    if isinstance(error, repo.StaleDraft):
        return HTTPException(status_code=409, detail=OLD_DRAFT)
    if isinstance(error, question_review.ChecksFailed):
        return HTTPException(status_code=422, detail=" ".join(error.problems) or "The checks did not pass.")
    if isinstance(error, (question_review.BadQuestion, competitor_lists.NameUnknown, competitor_lists.BadMerge)):
        return HTTPException(status_code=422, detail=f"{error} is not in the list." if isinstance(error, competitor_lists.NameUnknown) else str(error))
    if isinstance(error, KeyError):
        return HTTPException(status_code=404, detail="We could not find this category.")
    if isinstance(error, (requests.RequestException, providers.ProviderAuthError, ValueError)):
        logger.warning("Question set review: a service failed (%s)", type(error).__name__)
        return HTTPException(status_code=503, detail=UNAVAILABLE)
    raise error


async def _run(work, *args):
    try:
        return await asyncio.to_thread(work, *args)
    except Exception as error:  # noqa: BLE001 - mapped to a plain answer, or raised again by _problems
        raise _problems(error) from None


def _summary(category: dict) -> dict:
    category_id = category["category_id"]
    current = repo.get_category(category_id) or {}
    version = next((v for v in current.get("versions", []) if v.get("version") == current.get("current_version")), {})
    draft = question_review.view(category_id)
    competitors = competitor_lists.get(category_id)
    return {
        "category_id": category_id, "category_name": category["category_name"], "current_version": current.get("current_version"),
        "tiered": bool(version.get("tiers")),
        "draft": None if draft is None else {"version": draft["version"], "ready": draft["ready"]},
        "competitors": None if competitors is None else {"status": competitors["status"], "kept": len(competitors["selected"]), "found": len(competitors["candidates"])},
    }


@router.get("/categories")
async def list_categories() -> dict:
    return {
        "categories": await _run(lambda: [_summary(c) for c in repo.list_categories()]),
        "waiting_new_categories": await _run(jobs.count_waiting_categories),
    }


@router.get("/categories/{category_id}/competitors")
async def read_competitors(category_id: str) -> dict:
    await _run(_need_category, category_id)
    return {"competitors": await _run(competitor_lists.get, category_id)}


@router.post("/categories/{category_id}/competitors/find")
async def find_competitors(category_id: str) -> dict:
    """Read the stored answers of the category and list the products they name. Safe to repeat: the same answers give the same list."""
    return {"competitors": await _run(competitor_candidates.extract, category_id)}


@router.put("/categories/{category_id}/competitors")
async def review_competitors(category_id: str, body: CompetitorsBody) -> dict:
    await _run(_need_category, category_id)
    if await _run(competitor_lists.get, category_id) is None:
        raise HTTPException(status_code=409, detail="Please find the competitors first.")
    result = await _run(competitor_lists.review, category_id, body.selected, body.added, body.removed, body.reviewer.strip() or "admin",
                       None if body.merged is None else [m.model_dump() for m in body.merged])
    logger.info("Category %s: competitor list approved with %d names", category_id, len(result["selected"]))
    return {"competitors": result}


@router.put("/categories/{category_id}/terms")
async def save_category_terms(category_id: str, body: TermsBody) -> dict:
    """Save the category words (like "CRM"), separated by commas. Every question needs one of them. Safe to repeat."""
    terms = await _run(question_review.set_category_terms, category_id, body.text)
    logger.info("Category %s: category words saved (%d) by %s", category_id, len(terms), body.actor.strip() or "admin")
    return {"category_terms": terms, "draft": await _run(question_review.view, category_id)}


@router.get("/categories/{category_id}/draft")
async def read_draft(category_id: str) -> dict:
    await _run(_need_category, category_id)
    draft = await _run(question_review.view, category_id)
    return {"draft": draft, "reviews": await _run(repo.list_reviews, category_id), "job": _job_view(await _run(draft_jobs.latest, category_id))}


async def _start(category_id: str, kind: str, actor: str, revision: int | None) -> dict:
    """Check what can be checked at once, then queue the work. A second click gets the job that is already there."""
    await _run(question_review.check_start, category_id, kind, revision)
    job, created = await _run(draft_jobs.enqueue, category_id, kind, actor, revision)
    if created:
        logger.info("Category %s: draft job %s queued (%s)", category_id, job.id, kind)
    return {"job": _job_view(job)}


@router.post("/categories/{category_id}/draft", status_code=202)
async def make_draft(category_id: str, body: WhoBody) -> dict:
    """Queue the work of a new draft. The page asks for the job while it runs."""
    return await _start(category_id, "make", body.actor.strip() or "admin", None)


@router.post("/categories/{category_id}/draft/replace", status_code=202)
async def make_new_draft(category_id: str, body: ChangeBody) -> dict:
    """Queue the work of a new draft that takes the place of the current one from the latest approved competitors."""
    return await _start(category_id, "remake", body.actor.strip() or "admin", body.revision)


@router.post("/categories/{category_id}/draft/paste", status_code=201)
async def paste_draft(category_id: str, body: PasteBody) -> dict:
    """Make the draft from 15 questions that a person wrote, one on each line. Only the admin can do this."""
    return {"draft": await _run(question_review.paste_draft, category_id, body.text, body.revision, body.actor.strip() or "admin")}


@router.delete("/categories/{category_id}/draft")
async def throw_draft_away(category_id: str, actor: str = "admin") -> dict:
    return {"discarded": await _run(question_review.discard, category_id, actor.strip() or "admin")}


@router.put("/categories/{category_id}/draft/questions/{index}")
async def edit_question(category_id: str, index: int, body: EditBody) -> dict:
    return {"draft": await _run(question_review.edit_question, category_id, index, body.text, body.revision, body.actor.strip() or "admin")}


@router.post("/categories/{category_id}/draft/questions/{index}/remove")
async def remove_question(category_id: str, index: int, body: ChangeBody) -> dict:
    return {"draft": await _run(question_review.remove_question, category_id, index, body.revision, body.actor.strip() or "admin")}


@router.post("/categories/{category_id}/draft/questions/{index}/regenerate")
async def regenerate_question(category_id: str, index: int, body: ChangeBody) -> dict:
    return {"draft": await _run(question_review.regenerate_question, category_id, index, body.revision, body.actor.strip() or "admin")}


@router.post("/categories/{category_id}/draft/approve")
async def approve_draft(category_id: str, body: ChangeBody) -> dict:
    version = await _run(question_review.approve, category_id, body.revision, body.actor.strip() or "admin")
    return {"approved_version": version}
