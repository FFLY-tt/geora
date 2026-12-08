"""
Routes of the free diagnosis: POST /api/diagnoses, GET /api/diagnoses/{id}, POST /api/capture-lead and the
queue health check.

This module only wires HTTP routing to the job queue and the stored results. The work itself is done by the
worker (diagnosis/pipeline.py), and the scoring lives in `diagnosis/engines/`. The app, CORS and the error
handlers are in api/main.py.
"""

import asyncio
import logging
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from agent.first_steps import first_steps
from api import abuse
from diagnosis import normal_range, pipeline
from diagnosis.competitors import CompetitorInputError, parse_competitors, signature
from diagnosis.leads_store import save_lead
from diagnosis.models import DiagnosisRequest, DiagnosisResponse, LeadCaptureRequest, NotifyRequest
from diagnosis.result_cache import get_cached_result_with_id, get_result_by_diagnosis_id
from diagnosis.site_readiness import build_site_readiness
from diagnosis.source_bars import build_source_bars
from shared.config import settings
from shared.db.repositories import jobs

logger = logging.getLogger(__name__)

router = APIRouter()

DAILY_LIMIT_MESSAGE = "We have reached the number of free checks for today. Please come back tomorrow."
NOT_FOUND_MESSAGE = "We could not find this check. Please start a new one."
# What a fresh job shows before the worker starts. It is the same text the queue stores.
_DONE_TEXT = "Your results are ready"
# The id is the link to a result, so it must not be guessable: it is always a random uuid4. Anything else is answered as not found at once.
_DIAGNOSIS_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def _status_body(job_id: str, status: str, percent: int, text: str, error: str | None = None, result: dict | None = None) -> dict:
    return {"id": job_id, "status": status, "progress_percent": percent, "progress_text": text, "error": error, "result": result}


def _shape(entry: dict, diagnosis_id: str = "") -> dict:
    """The stored entry in the shape of the response model, so an old stored result has the same fields as a new one."""
    # The normal range is always made again from the stored answers, so a result saved with an older method gets the current
    # one. It uses no random numbers: the same answers give the same range.
    citation = next((d for d in entry.get("dimensions") or [] if isinstance(d, dict) and d.get("dimension") == "citation_visibility"), None)
    entry = {**entry, "normal_range": normal_range.for_citation(citation)}
    if "source_bars" not in entry or "site_readiness" not in entry:
        # Results saved before these blocks existed: they are made from what was stored.
        entry = {
            **entry,
            "source_bars": build_source_bars(entry.get("source_layers")),
            "site_readiness": build_site_readiness(entry.get("dimensions") or [], entry.get("domain", "")),
        }
    # The first steps are made from this result with the planning rules every time: no model call, no cost, nothing stored. The contact
    # address is a setting, so it is added here and not kept in the stored result.
    entry = {**entry, "first_steps": first_steps(entry, diagnosis_id), "contact_url": settings.contact_target()}
    return DiagnosisResponse(**entry).model_dump()


def _for_requester(entry: dict, competitors: list[dict]) -> dict:
    """
    The stored result with the competitor list of the person who asks. The stored entry is shared by everyone
    who asks for the same domain, so it is never changed here: the count is made again from the stored answers
    for each request. No AI call and no write.
    """
    if signature(entry.get("competitors")) != signature(competitors):
        comparison = pipeline.comparison(entry.get("company_name", ""), entry.get("domain", ""), competitors, entry)
        entry = {**entry, "competitors": competitors or None, "competitor_comparison": comparison}
    return entry


def _requester_competitors(entry: dict, text: str | None) -> list[dict]:
    """The list the requester typed, or none. A list that cannot be read counts as none when only reading."""
    try:
        return parse_competitors(text, entry.get("company_name", ""), entry.get("domain", ""))
    except CompetitorInputError:
        return []


@router.post("/api/diagnoses")
async def start_diagnosis(request: DiagnosisRequest, http_request: Request) -> JSONResponse:
    """
    Start a diagnosis, or join one that already exists.

    1. A result for this domain from the last FREE_RESULT_TTL_DAYS days (7) is returned at once (status done, 100 percent).
    2. A job with the same key that is queued or running is not started twice: its id is returned.
    3. Otherwise a job is added to the queue and 202 is returned with its id.

    There is no parameter to force a recompute. See result_cache.py for why that is a product decision.
    """
    try:
        competitors = parse_competitors(request.competitors, request.company_name, request.domain)
    except CompetitorInputError as error:
        raise HTTPException(status_code=422, detail=str(error))

    found = await asyncio.to_thread(get_cached_result_with_id, request.domain)
    if found:
        diagnosis_id, cached = found
        # This person's own list, counted again from the stored answers. No new diagnosis, no AI call, no write.
        cached = await asyncio.to_thread(_for_requester, {**cached, "company_name": request.company_name}, competitors)
        # "Since last time" belongs to the run that made the result, not to a repeat visit.
        cached = {key: value for key, value in cached.items() if not key.startswith("previous_")}
        logger.info("Diagnosis %s: answered from the stored result for %s", diagnosis_id, request.domain)
        return JSONResponse(_status_body(diagnosis_id, "done", 100, _DONE_TEXT, result=_shape(cached, diagnosis_id)))

    # New work from here on: the token, the budget of the day and the places of this IP are checked first. A stored result above costs nothing
    # and needs none of them.
    ip_key = await asyncio.to_thread(abuse.guard_new_diagnosis, request.turnstile_token, abuse.client_ip(http_request))
    key = pipeline.job_key(request.company_name, request.domain)
    engine = settings.answer_engine
    limit = settings.gemini_max_diagnoses_per_day if engine == "vertex_gemini" else None
    try:
        job, created = await asyncio.to_thread(
            jobs.enqueue, key, request.company_name, request.domain, competitors, engine, limit
        )
    except jobs.DailyLimitReached as error:
        await asyncio.to_thread(abuse.give_back, ip_key)
        logger.warning("Diagnosis refused for %s: %s", request.domain, error)
        raise HTTPException(status_code=429, detail=DAILY_LIMIT_MESSAGE)
    except Exception:
        await asyncio.to_thread(abuse.give_back, ip_key)
        raise
    if not created:
        await asyncio.to_thread(abuse.give_back, ip_key)
    if created:
        logger.info("Diagnosis %s: queued for %s", job.id, request.domain)
    else:
        logger.info("Diagnosis %s: joined by another request for %s", job.id, request.domain)
    return JSONResponse(_status_body(job.id, job.status, job.progress_percent, job.progress_text), status_code=202)


@router.get("/api/diagnoses/{diagnosis_id}")
async def read_diagnosis(diagnosis_id: str, competitors: str | None = None) -> dict:
    """
    The state of one diagnosis: status, progress, and the result once it is done. A page reload asks this with the
    id in its address. `competitors` is the asker's own list; the result shows that list and no one else's.
    """
    if not _DIAGNOSIS_ID.match(diagnosis_id):
        raise HTTPException(status_code=404, detail=NOT_FOUND_MESSAGE)
    job = await asyncio.to_thread(jobs.get, diagnosis_id)
    if job is None:
        # A result that was answered from storage has an id but no job.
        entry = await asyncio.to_thread(get_result_by_diagnosis_id, diagnosis_id)
        if entry is None:
            raise HTTPException(status_code=404, detail=NOT_FOUND_MESSAGE)
        entry = await asyncio.to_thread(_for_requester, entry, _requester_competitors(entry, competitors))
        return _status_body(diagnosis_id, "done", 100, _DONE_TEXT, result=_shape(entry, diagnosis_id))
    if job.status == "done":
        entry = await asyncio.to_thread(get_result_by_diagnosis_id, job.id)
        if entry is not None:
            entry = await asyncio.to_thread(_for_requester, entry, _requester_competitors(entry, competitors))
            return _status_body(job.id, "done", 100, job.progress_text, result=_shape(entry, job.id))
        # Done, but the result is not readable: say so, never show an empty page.
        return _status_body(job.id, "failed", job.progress_percent, job.progress_text, error=pipeline.REASON_TOO_MANY_TRIES)
    return _status_body(job.id, job.status, job.progress_percent, job.progress_text, error=job.error_reason)


@router.post("/api/diagnoses/{diagnosis_id}/notify")
async def notify_when_ready(diagnosis_id: str, request: NotifyRequest, http_request: Request) -> dict:
    """
    A visitor whose check waits for the questions of a new kind of product leaves an email. The address is kept on the
    job, and also as a lead. Saying it again with the same address changes nothing.
    """
    if not _DIAGNOSIS_ID.match(diagnosis_id):
        raise HTTPException(status_code=404, detail=NOT_FOUND_MESSAGE)
    job = await asyncio.to_thread(jobs.get, diagnosis_id)
    if job is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_MESSAGE)
    await asyncio.to_thread(abuse.guard_lead, abuse.client_ip(http_request))
    await asyncio.to_thread(jobs.set_notify_email, job.id, request.email)
    await asyncio.to_thread(save_lead, request.email, job.company_name, job.domain, [])
    logger.info("Diagnosis %s: an email was left to send the result to", job.id)
    return {"status": "ok"}


@router.get("/api/health/queue")
async def queue_health() -> dict:
    """
    Readiness: the database answers, and how busy the queue is. A database that cannot be reached gives the
    plain 503 of api/main.py. Not for customers.
    """
    stats = await asyncio.to_thread(jobs.queue_stats)
    return {"status": "ok", **stats}


@router.post("/api/capture-lead")
async def capture_lead(request: LeadCaptureRequest, http_request: Request) -> dict:
    """
    Store a captured lead (email left by the user to receive their
    diagnosis report). Only validates the request and delegates to
    leads_store.save_lead; storage logic itself lives there.
    """
    await asyncio.to_thread(abuse.guard_lead, abuse.client_ip(http_request))
    await asyncio.to_thread(
        save_lead,
        request.email,
        request.company_name,
        request.domain,
        request.dimensions,
    )
    return {"status": "ok"}
