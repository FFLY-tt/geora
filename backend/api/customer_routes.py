"""
The routes of the customer's own pages: the home of a workspace (this week, waiting for you, delivered) and the decision on a draft.

Every route needs a signed in person, and a workspace in the address that the person may see: anyone else gets 404, the same answer as
for a workspace that does not exist. A task is found only through its own workspace, so a task of another workspace is a 404 too.
Nothing here costs money. Starting work, changing a draft and checking its facts again are for the team (api/task_routes.py).
A customer may fill in a fact the draft asks for: it goes into the fact library and becomes a change request.
A customer decides with three actions: approve, reject (with a reason) or ask for changes (with a reason). The name of the person
comes from the session, never from the request.

The words in the messages follow the customer text rules of CLAUDE.md: plain, short, no brackets and no dashes.
"""

import asyncio
import hashlib
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from agent import draft_writer, planning
from api.auth import Person, acting_person, current_user, require_workspace
from api.task_routes import NEED_REASON, OLD_VERSION, _decide
from diagnosis import tracking_trend
from shared import task_states
from shared.db.models import Workspace
from shared.db.repositories import change_requests, facts, tasks, users
from shared.db.session import session_scope

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")
WORKSPACE = [Depends(require_workspace)]

NO_DRAFT_HERE = "We could not find this draft."
NEED_FACTS_TEXT = "This draft is missing facts. Please fill them in below."
NEED_CHECK_TEXT = "Some claims in this draft have no fact behind them yet. Please ask for changes."
STALE_CHECK_TEXT = "We are checking the facts of this draft again. Please come back soon."
FACT_ADDED_TEXT = "Thank you. We saved this fact. Our team will use it and bring the draft back to you."
NOT_NEEDED_TEXT = "We do not need this fact for the draft."
NEED_VALUE_TEXT = "Please write the fact."
CUSTOMER_SOURCE = "customer"
ASKED_TEXT = "You asked for changes. We will bring this draft back to you."
NOT_WAITING = "This draft is not waiting for you."
PUBLISHED_STATES = (task_states.EXECUTED, task_states.MEASURED)
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


class DecisionBody(BaseModel):
    version: int = Field(..., ge=1)


class FactBody(DecisionBody):
    # The words of one of the facts we still need, exactly as the draft shows them.
    need: str = Field(..., min_length=1, max_length=2000)
    value: str = Field(..., min_length=1, max_length=2000)


class ReasonBody(DecisionBody):
    reason: str = Field("", max_length=2000)


@router.get("/me")
async def me(request: Request) -> dict:
    """Who is signed in and the workspaces they may open. The page uses it to find the home of the customer."""
    user = await current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Please sign in.")
    ids = await asyncio.to_thread(users.workspace_ids, user)
    with session_scope() as session:
        rows = session.execute(select(Workspace.id, Workspace.name, Workspace.domain).where(Workspace.id.in_(ids)).order_by(Workspace.id)).all()
    return {"email": user.email, "is_owner": user.is_owner, "workspaces": [{"id": r.id, "name": r.name, "domain": r.domain} for r in rows]}


def _fact_field(need: str) -> str:
    """
    The name of the fact in the library: a fixed prefix and the words of the need, in lower case. The prefix keeps a customer's answer
    from replacing a fact the team wrote. A long need is cut and gets a short hash, so two long needs never share a name.
    """
    words = " ".join(need.split()).lower()
    if len(words) > 150:
        words = f"{words[:150]} {hashlib.sha1(words.encode()).hexdigest()[:10]}"
    return f"needed: {words}"


def _facts_given(workspace_id: int, needed: list[str]) -> dict[str, str]:
    """What the customer already told us for each fact we need: {need: value}."""
    stored = {f.field: f for f in facts.list_facts(workspace_id)}
    return {need: stored[_fact_field(need)].value for need in needed if _fact_field(need) in stored and stored[_fact_field(need)].source == CUSTOMER_SOURCE}


def _percent(value) -> int | None:
    return None if value is None else round(float(value) * 100)


def _this_week(workspace_id: int) -> dict | None:
    """The latest tracking result in the words of the page: one state, one direction and the normal range. No raw numbers beyond that."""
    view = tracking_trend.view(workspace_id)
    if view is None or view["latest"] is None:
        return None
    latest = view["latest"]
    group = (latest["groups"].get("all") or {})
    rolling, comparison = group.get("rolling"), group.get("comparison")
    direction = None
    if comparison is not None:
        direction = {tracking_trend.VERDICT_UP: "up", tracking_trend.VERDICT_DOWN: "down"}.get(comparison["verdict"], "within")
    return {
        "mentioned": view["state"] == tracking_trend.STATE_MENTIONED,
        "checked_at": latest["finished_at"],
        "percent": _percent(rolling["rate"]) if rolling else None,
        "range_low": _percent(rolling["low"]) if rolling else None,
        "range_high": _percent(rolling["high"]) if rolling else None,
        "start_percent": _percent(comparison["baseline_rate"]) if comparison else None,
        "direction": direction,
        "first_signs": [m["status"] for m in view.get("milestones", [])][:3],
    }


def _draft_of(task: tasks.TaskView) -> dict:
    draft = (task.content or {}).get("draft")
    return draft if isinstance(draft, dict) else {}


def _title(task: tasks.TaskView) -> str:
    return _draft_of(task).get("title") or task.title or "Untitled page"


def _blocked(task: tasks.TaskView, asked: bool) -> str | None:
    """The one sentence that says why a customer cannot approve yet, or None."""
    draft = _draft_of(task)
    if task.status != task_states.AWAITING_APPROVAL or not draft:
        return NOT_WAITING
    if asked:
        return ASKED_TEXT
    if draft_writer.open_fact_markers(draft):
        return NEED_FACTS_TEXT
    # No sign that a check ran is the same as no check: the customer cannot approve it.
    if draft.get("check_stale") or draft.get("claims_checked") is None:
        return STALE_CHECK_TEXT
    if draft.get("unsupported_claims"):
        return NEED_CHECK_TEXT
    return None


def _waiting_item(task: tasks.TaskView) -> dict:
    return {"id": task.id, "title": _title(task), "description": _draft_of(task).get("description") or ""}


def _month(moment: datetime) -> tuple[str, str]:
    return f"{moment.year}-{moment.month:02d}", f"{MONTHS[moment.month - 1]} {moment.year}"


def _delivered(workspace_id: int) -> dict:
    """
    Only pages with proof: the task was approved by a person, the page is live (the site gave a link and its state is published) and
    we know when. A task without any of these is not listed, so the number on top is the number of rows.
    """
    rows = []
    for task in tasks.list_for_workspace(workspace_id, limit=1000):
        if task.status not in PUBLISHED_STATES:
            continue
        published = (task.content or {}).get("published") or {}
        approval = tasks.get_approval(task.id)
        when = tasks.published_at(task.id)
        if not published.get("link") or published.get("status") != "publish" or approval is None or approval.decision != "approved" or when is None:
            continue
        rows.append({"id": task.id, "title": _title(task), "link": published["link"], "published_at": when.isoformat(), "approved_by": approval.approver, "_when": when})
    rows.sort(key=lambda r: r["_when"], reverse=True)
    months: dict[str, dict] = {}
    for row in rows:
        key, label = _month(row.pop("_when"))
        months.setdefault(key, {"month": key, "label": label, "items": []})["items"].append(row)
    return {"count": len(rows), "months": list(months.values())}


def _home(workspace_id: int) -> dict:
    with session_scope() as session:
        workspace = session.get(Workspace, workspace_id)
        company = {"name": workspace.name, "domain": workspace.domain}
    asked = change_requests.open_task_ids(workspace_id)
    waiting, with_us = [], []
    for task in tasks.list_for_workspace(workspace_id, task_states.AWAITING_APPROVAL, limit=200):
        if not _draft_of(task) or not planning.line_is_open(task.kind):
            continue
        (with_us if task.id in asked else waiting).append(_waiting_item(task))
    for item in with_us:
        request = change_requests.open_for(item["id"])
        item["reason"] = request.reason if request else ""
    return {"company": company, "this_week": _this_week(workspace_id), "waiting": waiting, "with_us": with_us, "delivered": _delivered(workspace_id)}


@router.get("/workspaces/{workspace_id}/home", dependencies=WORKSPACE)
async def home(workspace_id: int) -> dict:
    return await asyncio.to_thread(_home, workspace_id)


def _task_of(workspace_id: int, task_id: str) -> tasks.TaskView:
    try:
        task = tasks.get(task_id)
    except tasks.TaskNotFound:
        raise HTTPException(status_code=404, detail=NO_DRAFT_HERE) from None
    if task.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail=NO_DRAFT_HERE)
    return task


def _detail(workspace_id: int, task_id: str) -> dict:
    task = _task_of(workspace_id, task_id)
    draft = _draft_of(task)
    # A draft the team has not handed over yet is not shown.
    if not draft or task.status in (task_states.PROPOSED, task_states.DRAFTED, task_states.FAILED):
        raise HTTPException(status_code=404, detail=NO_DRAFT_HERE)
    asked = change_requests.open_for(task_id)
    blocked = _blocked(task, asked is not None)
    approval = tasks.get_approval(task_id)
    return {
        "id": task.id, "title": _title(task), "description": draft.get("description") or "", "body": draft.get("body") or "",
        "status": task.status, "version": tasks.current_version(task_id),
        "facts_needed": draft_writer.open_fact_markers(draft),
        "facts_given": _facts_given(workspace_id, draft_writer.open_fact_markers(draft)),
        "unsupported_claims": [{"quote": c.get("quote") or c.get("claim") or "", "reason": c.get("reason") or ""} for c in draft.get("unsupported_claims") or []],
        "claims_checked": draft.get("claims_checked"),
        "can_decide": blocked is None, "blocked_reason": blocked,
        "can_add_facts": task.status == task_states.AWAITING_APPROVAL,
        "can_reject": task.status == task_states.AWAITING_APPROVAL and asked is None,
        "can_ask_for_changes": task.status == task_states.AWAITING_APPROVAL and asked is None,
        "asked_for_changes": None if asked is None else {"reason": asked.reason, "by": asked.requested_by, "at": asked.created_at.isoformat()},
        "decision": None if approval is None else {"decision": approval.decision, "by": approval.approver, "at": approval.decided_at.isoformat(), "reason": approval.reason},
    }


@router.get("/workspaces/{workspace_id}/drafts/{task_id}", dependencies=WORKSPACE)
async def read_draft(workspace_id: int, task_id: str) -> dict:
    return await asyncio.to_thread(_detail, workspace_id, task_id)


@router.post("/workspaces/{workspace_id}/drafts/{task_id}/approve", dependencies=WORKSPACE)
async def approve_draft(workspace_id: int, task_id: str, body: DecisionBody, person: Person = Depends(acting_person)) -> dict:
    task = await asyncio.to_thread(_task_of, workspace_id, task_id)
    blocked = await asyncio.to_thread(lambda: _blocked(task, change_requests.open_for(task_id) is not None))
    if blocked and task.status == task_states.AWAITING_APPROVAL:
        raise HTTPException(status_code=422, detail=blocked)
    await _decide(task_id, "approved", person, body.version)
    return await asyncio.to_thread(_detail, workspace_id, task_id)


@router.post("/workspaces/{workspace_id}/drafts/{task_id}/reject", dependencies=WORKSPACE)
async def reject_draft(workspace_id: int, task_id: str, body: ReasonBody, person: Person = Depends(acting_person)) -> dict:
    await asyncio.to_thread(_task_of, workspace_id, task_id)
    if not body.reason.strip():
        raise HTTPException(status_code=422, detail=NEED_REASON)
    if await asyncio.to_thread(change_requests.open_for, task_id) is not None:
        raise HTTPException(status_code=409, detail=ASKED_TEXT)
    await _decide(task_id, "rejected", person, body.version, body.reason)
    return await asyncio.to_thread(_detail, workspace_id, task_id)


@router.post("/workspaces/{workspace_id}/drafts/{task_id}/changes", dependencies=WORKSPACE)
async def ask_for_changes(workspace_id: int, task_id: str, body: ReasonBody, person: Person = Depends(acting_person)) -> dict:
    """Keep what the customer wants changed. The draft leaves their list until the team has changed it and checked it again."""
    task = await asyncio.to_thread(_task_of, workspace_id, task_id)
    if not body.reason.strip():
        raise HTTPException(status_code=422, detail="Please say what you want us to change.")
    try:
        request, created = await asyncio.to_thread(change_requests.request, task_id, body.version, body.reason, person.name, person.user_id)
    except change_requests.NotWaiting:
        raise HTTPException(status_code=409, detail=NOT_WAITING) from None
    except change_requests.OldDraft:
        raise HTTPException(status_code=409, detail=OLD_VERSION) from None
    tasks.log(task_id, "changes_requested", f"by {person.name}", {"version": body.version, "request": request.id, "created": created})
    logger.info("Task %s: changes %s by user %s", task_id, "asked for" if created else "were already asked for", person.user_id)
    return await asyncio.to_thread(_detail, workspace_id, task_id)


@router.post("/workspaces/{workspace_id}/drafts/{task_id}/facts", dependencies=WORKSPACE)
async def add_fact(workspace_id: int, task_id: str, body: FactBody, person: Person = Depends(acting_person)) -> dict:
    """
    The customer fills in one of the facts the draft still needs. The fact goes into the library of the workspace (source customer, with
    who and when), and it becomes a change request, so the draft comes back after the team has used it. Only a fact the draft is
    asking for is saved. Saying the same thing twice changes nothing.
    """
    task = await asyncio.to_thread(_task_of, workspace_id, task_id)
    if task.status != task_states.AWAITING_APPROVAL or not _draft_of(task):
        raise HTTPException(status_code=409, detail=NOT_WAITING)
    need = " ".join(body.need.split())
    if need not in draft_writer.open_fact_markers(_draft_of(task)):
        raise HTTPException(status_code=422, detail=NOT_NEEDED_TEXT)
    if not body.value.strip():
        raise HTTPException(status_code=422, detail=NEED_VALUE_TEXT)
    reason = f"New fact for {need}: {' '.join(body.value.split())}"
    try:
        # Asking first fails fast on an old draft or one that already moved on, before anything is written.
        request, created = await asyncio.to_thread(change_requests.request, task_id, body.version, reason, person.name, person.user_id)
    except change_requests.NotWaiting:
        raise HTTPException(status_code=409, detail=NOT_WAITING) from None
    except change_requests.OldDraft:
        raise HTTPException(status_code=409, detail=OLD_VERSION) from None
    try:
        await asyncio.to_thread(facts.put_fact, workspace_id, _fact_field(need), body.value, CUSTOMER_SOURCE, person.name)
    except facts.FactInvalid:
        raise HTTPException(status_code=422, detail=NEED_VALUE_TEXT) from None
    if not created:
        await asyncio.to_thread(change_requests.add_line, task_id, reason)
    tasks.log(task_id, "fact_added", f"by {person.name}", {"version": body.version, "request": request.id, "created": created})
    logger.info("Task %s: customer fact added by user %s (workspace %s, request %s)", task_id, person.user_id, workspace_id, request.id)
    return await asyncio.to_thread(_detail, workspace_id, task_id)
