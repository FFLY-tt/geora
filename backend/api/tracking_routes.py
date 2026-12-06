"""
Routes of the tracking page of /admin: the competitors the customer confirmed, the 30 questions of paid tracking (a draft the
person reviews, then locked), the two rounds of the baseline and the locked baseline with its raw answers. Admin only.
Nothing here is shown to customers yet.
"""

import asyncio
import logging
from functools import partial

import requests
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.admin_text import AdminRoute
from api.auth import require_admin, require_workspace
from api.question_set_routes import CompetitorsBody
from diagnosis import question_review, tracking_questions, tracking_rounds, tracking_schedule, tracking_trend
from shared import providers
from shared.config import settings
from shared.db.models import Workspace
from shared.db.repositories import brand_checks, competitor_lists, facts
from shared.db.repositories import tracking as repo
from shared.db.session import session_scope

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/workspaces/{workspace_id}/tracking", dependencies=[Depends(require_workspace)], route_class=AdminRoute)
OWNER = [Depends(require_admin)]  # a member of the workspace may read; every change and every paid round is for owners

OLD_DRAFT = "Someone changed this draft. Please reload the page and look again."
NO_DRAFT = "There is no draft."
DAILY_LIMIT = "The limit of brand checks for today is reached. Please try again tomorrow."
UNAVAILABLE = "A service we need is not available right now. Please try again later."


class WhoBody(BaseModel):
    actor: str = Field("admin", max_length=200)


class ChangeBody(WhoBody):
    revision: int = Field(..., ge=0)


class ScheduleBody(BaseModel):
    weekday: int = Field(..., ge=0, le=6)
    hour: int = Field(..., ge=0, le=23)
    timezone: str = Field(tracking_schedule.DEFAULT_TIMEZONE, max_length=64)


class EditBody(ChangeBody):
    text: str = Field(..., max_length=2000)


def _problems(error: Exception) -> HTTPException:
    if isinstance(error, tracking_questions.NotReady) or isinstance(error, tracking_rounds.NotYet):
        return HTTPException(status_code=409, detail=str(error))
    if isinstance(error, competitor_lists.NotApproved):
        return HTTPException(status_code=409, detail="Confirm the competitors of this customer first.")
    if isinstance(error, repo.DraftExists):
        return HTTPException(status_code=409, detail="There is a draft already. Approve it or throw it away first.")
    if isinstance(error, repo.NoDraft):
        return HTTPException(status_code=404, detail=NO_DRAFT)
    if isinstance(error, repo.StaleDraft):
        return HTTPException(status_code=409, detail=OLD_DRAFT)
    if isinstance(error, tracking_schedule.BadSchedule):
        return HTTPException(status_code=422, detail=str(error))
    if isinstance(error, repo.BaselineLocked):
        return HTTPException(status_code=409, detail="The baseline is locked and cannot change.")
    if isinstance(error, question_review.ChecksFailed):
        return HTTPException(status_code=422, detail=" ".join(error.problems) or "The checks did not pass.")
    if isinstance(error, (question_review.BadQuestion, competitor_lists.BadMerge)):
        return HTTPException(status_code=422, detail=str(error))
    if isinstance(error, competitor_lists.NameUnknown):
        return HTTPException(status_code=422, detail=f"{error} is not in the list.")
    if isinstance(error, brand_checks.DailyLimit):
        return HTTPException(status_code=429, detail=DAILY_LIMIT)
    if isinstance(error, KeyError):
        return HTTPException(status_code=404, detail="We could not find this customer.")
    if isinstance(error, (requests.RequestException, providers.ProviderAuthError, ValueError)):
        logger.warning("Tracking page: a service failed (%s)", type(error).__name__)
        return HTTPException(status_code=503, detail=UNAVAILABLE)
    raise error


async def _run(work, *args):
    try:
        return await asyncio.to_thread(work, *args)
    except Exception as error:  # noqa: BLE001 - mapped to a plain answer, or raised again by _problems
        raise _problems(error) from None


def _need_workspace(workspace_id: int) -> None:
    with session_scope() as session:
        if session.get(Workspace, workspace_id) is None:
            raise KeyError(workspace_id)


def _state(workspace_id: int) -> dict:
    _need_workspace(workspace_id)
    company = tracking_questions.workspace_company(workspace_id)
    try:
        category = tracking_questions.category_set(workspace_id)
        category_info = {"ready": True, "category_id": category["category_id"], "category_name": category["category_name"], "version": category["version"]}
    except tracking_questions.NotReady as error:
        category_info = {"ready": False, "reason": str(error)}
    active = repo.get_active(workspace_id)
    rounds = repo.list_rounds(active["id"]) if active else []
    baseline = repo.get_baseline(active["id"]) if active else None
    next_round = {"can_start": False, "reason": ""}
    if active and baseline is None:
        try:
            probe = {r["seq"]: r for r in rounds if r["kind"] == "baseline"}
            next_round = {"can_start": False, "reason": "Both rounds were started."} if 2 in probe else _next_round_reason(active, probe)
        except tracking_rounds.NotYet as error:
            next_round["reason"] = str(error)
    elif baseline is not None:
        next_round["reason"] = "The baseline is locked."
    elif not active:
        next_round["reason"] = "Approve the tracking questions first."
    schedule = repo.get_schedule(workspace_id)
    previous = repo.get_previous(workspace_id)
    return {
        "trend": tracking_trend.view(workspace_id),
        "schedule": _schedule_view(schedule, baseline is not None),
        "previous": None if previous is None else {
            "version": previous["version"], "rounds": repo.list_rounds(previous["id"]), "baseline": repo.get_baseline(previous["id"]),
        },
        "company": company, "category": category_info, "facts": len(facts.list_facts(workspace_id)),
        "competitors": competitor_lists.get(tracking_questions.competitor_key(workspace_id)),
        "draft": tracking_questions.view(workspace_id), "reviews": repo.list_reviews(workspace_id),
        "active": None if active is None else {
            "version": active["version"], "category_version": active["category_version"], "questions": active["questions"],
            "approved_by": active["details"].get("approved_by"), "approved_at": active["details"].get("approved_at"),
        },
        "rounds": rounds, "baseline": baseline, "next_round": next_round, "gap_days": settings.tracking_baseline_gap_days,
        "engine": settings.answer_engine,
    }


def _schedule_view(schedule: dict | None, has_baseline: bool) -> dict:
    """What the page shows about the weekly tracking. `can_start` is true when the baseline is locked and the tracking has not started."""
    from datetime import datetime, timezone

    if schedule is None:
        return {"started": False, "can_start": has_baseline, "default": {"weekday": 0, "hour": 9, "timezone": tracking_schedule.DEFAULT_TIMEZONE}}
    now = datetime.now(timezone.utc)
    return {
        "started": True, "state": schedule["state"], "weekday": schedule["weekday"], "hour": schedule["hour"], "timezone": schedule["timezone"],
        "next_run": tracking_schedule.next_slot(schedule, now).isoformat() if schedule["state"] == "active" else None,
        "parallel_until": schedule["parallel_until"],
    }


def _next_round_reason(active: dict, rounds: dict) -> dict:
    from datetime import datetime, timedelta, timezone

    if 1 not in rounds:
        return {"can_start": True, "reason": ""}
    first = rounds[1]
    if first["status"] != "done":
        return {"can_start": False, "reason": "The first round has not finished yet."}
    ready = datetime.fromisoformat(first["finished_at"]) + timedelta(days=settings.tracking_baseline_gap_days)
    if datetime.now(timezone.utc) < ready:
        return {"can_start": False, "reason": f"The second round can start on {ready.strftime('%B')} {ready.day}."}
    return {"can_start": True, "reason": ""}


@router.get("")
async def read_state(workspace_id: int) -> dict:
    return await _run(_state, workspace_id)


@router.post("/competitors/start", dependencies=OWNER)
async def start_competitors(workspace_id: int) -> dict:
    """Make the competitor list of this customer from the kept names of the kind of product. Names added by hand stay."""
    await _run(_need_workspace, workspace_id)
    return {"competitors": await _run(tracking_questions.start_competitors, workspace_id)}


@router.put("/competitors", dependencies=OWNER)
async def confirm_competitors(workspace_id: int, body: CompetitorsBody) -> dict:
    await _run(_need_workspace, workspace_id)
    key = tracking_questions.competitor_key(workspace_id)
    if await _run(competitor_lists.get, key) is None:
        raise HTTPException(status_code=409, detail="Please make the list of competitors first.")
    result = await _run(
        competitor_lists.review, key, body.selected, body.added, body.removed, body.reviewer.strip() or "admin",
        None if body.merged is None else [m.model_dump() for m in body.merged],
    )
    logger.info("Workspace %s: competitor list confirmed with %d names", workspace_id, len(result["selected"]))
    return {"competitors": result}


@router.post("/draft", status_code=201, dependencies=OWNER)
async def make_draft(workspace_id: int, body: WhoBody) -> dict:
    await _run(_need_workspace, workspace_id)
    return {"draft": await _run(tracking_questions.create_draft, workspace_id, body.actor.strip() or "admin")}


@router.put("/draft/questions/{index}", dependencies=OWNER)
async def edit_question(workspace_id: int, index: int, body: EditBody) -> dict:
    return {"draft": await _run(tracking_questions.edit_question, workspace_id, index, body.text, body.revision, body.actor.strip() or "admin")}


@router.post("/draft/questions/{index}/remove", dependencies=OWNER)
async def remove_question(workspace_id: int, index: int, body: ChangeBody) -> dict:
    return {"draft": await _run(tracking_questions.remove_question, workspace_id, index, body.revision, body.actor.strip() or "admin")}


@router.post("/draft/questions/{index}/regenerate", dependencies=OWNER)
async def regenerate_question(workspace_id: int, index: int, body: ChangeBody) -> dict:
    return {"draft": await _run(tracking_questions.regenerate_question, workspace_id, index, body.revision, body.actor.strip() or "admin")}


@router.post("/draft/approve", dependencies=OWNER)
async def approve_draft(workspace_id: int, body: ChangeBody) -> dict:
    locked = await _run(tracking_questions.approve, workspace_id, body.revision, body.actor.strip() or "admin")
    return {"approved_version": locked["version"]}


@router.delete("/draft", dependencies=OWNER)
async def throw_draft_away(workspace_id: int, actor: str = "admin") -> dict:
    return {"discarded": await _run(tracking_questions.discard, workspace_id, actor.strip() or "admin")}


@router.post("/baseline/next", status_code=202, dependencies=OWNER)
async def start_next_round(workspace_id: int) -> dict:
    """Start round 1 of the baseline, or round 2 when the gap has passed. Asking again returns the round that is there."""
    await _run(_need_workspace, workspace_id)
    started, created = await _run(tracking_rounds.start_next_baseline_round, workspace_id)
    logger.info("Workspace %s: baseline round %s %s", workspace_id, started["seq"], "queued" if created else "was there already")
    return {"round": started, "created": created}


@router.post("/rounds/{round_id}/retry", status_code=202, dependencies=OWNER)
async def retry_round(workspace_id: int, round_id: str) -> dict:
    found = await _run(repo.get_round, round_id)
    if found is None or found["workspace_id"] != workspace_id:
        raise HTTPException(status_code=404, detail="We could not find this round.")
    if not await _run(repo.retry_failed, round_id):
        raise HTTPException(status_code=409, detail="Only a round that failed can be tried again.")
    return {"round": await _run(repo.get_round, round_id)}


@router.get("/rounds/{round_id}/answers")
async def read_answers(workspace_id: int, round_id: str) -> dict:
    """The raw answers of one round, with the words of each question."""
    found = await _run(repo.get_round, round_id)
    if found is None or found["workspace_id"] != workspace_id:
        raise HTTPException(status_code=404, detail="We could not find this round.")
    tracking_set = await _run(repo.get_set, found["set_id"])
    questions = [q["text"] for q in tracking_set["questions"]]
    answers = await _run(repo.answers_of, round_id)
    return {"round": found, "answers": [{**a, "question": questions[a["question_index"]]} for a in answers]}


def _need_schedule(workspace_id: int) -> dict:
    schedule = repo.get_schedule(workspace_id)
    if schedule is None:
        raise tracking_rounds.NotYet("Start the weekly tracking first.")
    return schedule


def _start_weekly(workspace_id: int, body: ScheduleBody | None) -> dict:
    """Start the weekly tracking of a workspace whose baseline is locked. Starting again changes nothing."""
    _need_workspace(workspace_id)
    active = repo.get_active(workspace_id)
    if active is None or repo.get_baseline(active["id"]) is None:
        raise tracking_rounds.NotYet("The weekly tracking starts when the baseline is locked.")
    if body is not None:
        tracking_schedule.check(body.weekday, body.hour, body.timezone)
    schedule, created = repo.ensure_schedule(workspace_id)
    if body is not None:
        schedule = repo.change_schedule(workspace_id, weekday=body.weekday, hour=body.hour, timezone=body.timezone)
    logger.info("Workspace %s: weekly tracking %s", workspace_id, "started" if created else "was started already")
    return schedule


def _change(workspace_id: int, **values) -> dict:
    _need_schedule(workspace_id)
    return repo.change_schedule(workspace_id, **values)


@router.post("/weekly/start", dependencies=OWNER)
async def start_weekly(workspace_id: int, body: ScheduleBody | None = None) -> dict:
    schedule = await _run(_start_weekly, workspace_id, body)
    return {"schedule": _schedule_view(schedule, True)}


@router.put("/weekly/schedule", dependencies=OWNER)
async def change_weekly_schedule(workspace_id: int, body: ScheduleBody) -> dict:
    await _run(tracking_schedule.check, body.weekday, body.hour, body.timezone)
    schedule = await _run(partial(_change, workspace_id, weekday=body.weekday, hour=body.hour, timezone=body.timezone))
    logger.info("Workspace %s: weekly tracking day %s hour %s %s", workspace_id, body.weekday, body.hour, body.timezone)
    return {"schedule": _schedule_view(schedule, True)}


@router.post("/weekly/pause", dependencies=OWNER)
async def pause_weekly(workspace_id: int) -> dict:
    schedule = await _run(partial(_change, workspace_id, state="paused"))
    logger.info("Workspace %s: weekly tracking paused", workspace_id)
    return {"schedule": _schedule_view(schedule, True)}


@router.post("/weekly/resume", dependencies=OWNER)
async def resume_weekly(workspace_id: int) -> dict:
    schedule = await _run(partial(_change, workspace_id, state="active"))
    logger.info("Workspace %s: weekly tracking resumed", workspace_id)
    return {"schedule": _schedule_view(schedule, True)}


@router.post("/weekly/run", status_code=202, dependencies=OWNER)
async def run_weekly_now(workspace_id: int) -> dict:
    """Make the round of this week at once. The scheduler then makes no second one for the week."""
    made = await _run(tracking_schedule.run_now, workspace_id)
    for round_row, created in made:
        logger.info("Workspace %s: weekly round %s %s", workspace_id, round_row["id"], "made by a person" if created else "was there already")
    return {"rounds": [{"round": r, "created": c} for r, c in made]}


def _check_view(check: brand_checks.CheckView) -> dict:
    return {
        "id": check.id, "status": check.status, "actor": check.actor, "engine": check.engine, "answers": check.answers or [], "tone": check.tone,
        "tone_reason": check.tone_reason, "cost_usd": None if check.cost_usd is None else str(check.cost_usd), "calls": check.calls,
        "error": check.error_reason, "created_at": check.created_at.isoformat(), "finished_at": check.finished_at.isoformat() if check.finished_at else None,
    }


def _list_checks(workspace_id: int) -> dict:
    _need_workspace(workspace_id)
    return {"checks": [_check_view(c) for c in brand_checks.list_for_workspace(workspace_id)], "limit_per_day": brand_checks.MAX_PER_DAY}


def _start_check(workspace_id: int, actor: str) -> dict:
    _need_workspace(workspace_id)
    check, created = brand_checks.enqueue(workspace_id, actor)
    logger.info("Workspace %s: brand check %s %s by %s", workspace_id, check.id, "queued" if created else "was there already", actor)
    return {"check": _check_view(check), "created": created}


@router.get("/brand-checks")
async def read_brand_checks(workspace_id: int) -> dict:
    """Every brand check of the customer, newest first. It is kept apart from the tracking rounds and never counted in a trend."""
    return await _run(_list_checks, workspace_id)


@router.post("/brand-check", status_code=202, dependencies=OWNER)
async def start_brand_check(workspace_id: int, body: WhoBody) -> dict:
    """Queue one brand check. A check that is queued or running is shared, so a double click makes one."""
    return await _run(_start_check, workspace_id, body.actor.strip() or "admin")
