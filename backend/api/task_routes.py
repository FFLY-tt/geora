"""
Routes of the approval page: plan the tasks of a saved diagnosis, list and read tasks, ask for a draft, edit it, and
approve or reject it. Planning and writing run in the worker (agent_jobs), so a request only adds a job and answers at once.

Every route needs a signed in owner (api/main.py adds the check to the whole router). A customer works only through
api/customer_routes.py. The name of the person who decides comes from the session. Nothing here sends or publishes anything outside geora: an approved task only waits for the
publish step, which does not exist yet (T2.6).
"""

import asyncio
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from api.admin_text import AdminRoute
from api.agent_routes import give_back_places, take_places
from api.auth import Person, acting_person, current_user, require_admin, require_task, require_workspace, token_is_valid
from agent import draft_writer, fix_apply, planning
from agent.connectors import wordpress
from shared import secret_box, task_states
from shared.db.models import Workspace
from shared.db.repositories import agent_jobs, api_calls, change_requests, facts, results, tasks, wordpress as wordpress_repo
from shared.db.session import session_scope

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", route_class=AdminRoute)
OWNER = [Depends(require_admin)]
WORKSPACE = [Depends(require_workspace)]
TASK = [Depends(require_task)]
TASK_OWNER = [Depends(require_task), Depends(require_admin)]

STATUS_NAMES = task_states.ALL_STATES
NEED_REASON = "Please say why you reject this draft."
OLD_VERSION = "Someone saved a newer copy of this draft. Please reload the page and look again."
NO_DRAFT = "This task has no draft yet."
NEED_FACTS = "Fill in or remove every missing fact before approving."
NEED_FRESH_CHECK = "The facts of this draft have not been checked since it was changed. Check them again first."
ASKED_OPEN = "The customer asked for changes. Answer the request before this draft is decided."
NEED_CHANGE_FIRST = "Change the draft first. The customer asked for changes."
TICKET_NOT_EDITABLE = "A fix ticket cannot be edited. You can reject it."
TICKET_NOT_A_POST = "A fix ticket is not published as a post."
NEED_CHECK = "This draft still has claims with no fact behind them. Please confirm that you checked every one."


class PlanBody(BaseModel):
    diagnosis_id: str = Field(..., min_length=1, max_length=100)


class EditBody(BaseModel):
    base_version: int = Field(..., ge=1)
    title: str | None = Field(None, max_length=300)
    description: str | None = Field(None, max_length=1000)
    body: str | None = Field(None, max_length=60000)


class ApproveBody(BaseModel):
    version: int = Field(..., ge=1)
    confirmed_unsupported_claims: bool = False


class WordpressBody(BaseModel):
    site_url: str = Field(..., max_length=300)
    username: str = Field(..., max_length=200)
    # Write only: it is never sent back. Empty keeps the password that is stored.
    app_password: str | None = Field(None, max_length=200)
    publish_status: str = Field("draft", max_length=20)


class RejectBody(ApproveBody):
    reason: str = Field("", max_length=2000)


def _job_json(job: agent_jobs.AgentJobView | None) -> dict | None:
    if job is None:
        return None
    return {
        "id": job.id, "kind": job.kind, "status": job.status, "attempts": job.attempts, "error": job.error_reason,
        "result": job.result, "created_at": job.created_at.isoformat(), "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def _workspace_name(workspace_id: int) -> str | None:
    with session_scope() as session:
        workspace = session.get(Workspace, workspace_id)
        return workspace.name if workspace else None


async def _need_workspace(workspace_id: int) -> None:
    if await asyncio.to_thread(_workspace_name, workspace_id) is None:
        raise HTTPException(status_code=404, detail="We could not find this workspace.")


def _task_or_404(task_id: str) -> tasks.TaskView:
    try:
        return tasks.get(task_id)
    except tasks.TaskNotFound:
        raise HTTPException(status_code=404, detail="We could not find this task.") from None


def _write_blocked(task: tasks.TaskView) -> str | None:
    """The one sentence that says why a draft cannot be written yet, or None. Checked before any job is made."""
    if task.status == task_states.PROPOSED and task.kind in draft_writer.SUPPORTED_KINDS and len(facts.list_facts(task.workspace_id)) < draft_writer.MIN_FACTS:
        return draft_writer.NOT_ENOUGH_FACTS
    return None


def _summary(task: tasks.TaskView) -> dict:
    content = task.content or {}
    blocked = _write_blocked(task)
    return {
        "write_blocked": blocked,
        "id": task.id, "kind": task.kind, "title": task.title, "status": task.status, "priority": content.get("priority"),
        # False for a task of a line of work that is not open yet: the page shows it with a note.
        "line_open": planning.line_is_open(task.kind),
        "cost_estimate_usd": content.get("cost_estimate_usd"), "has_draft": bool(content.get("draft")),
        "can_retry": task.status == task_states.FAILED and tasks.can_retry(task.id),
        "can_write": task.status == task_states.PROPOSED and task.kind in draft_writer.SUPPORTED_KINDS and blocked is None,
    }


def _detail(task_id: str) -> dict:
    task = _task_or_404(task_id)
    content = dict(task.content or {})
    draft = content.pop("draft", None)
    if isinstance(draft, dict):
        draft = {k: v for k, v in draft.items() if k != "raw"}
    approval = tasks.get_approval(task_id)
    spent, calls = api_calls.run_cost(task_id)
    return {
        "task": {**_summary(task), "workspace_id": task.workspace_id, "failure_reason": task.failure_reason, "plan": content},
        "draft": draft,
        "version": tasks.current_version(task_id),
        "versions": tasks.list_versions(task_id),
        "approval": None if approval is None else {
            "decision": approval.decision, "approver": approval.approver, "reason": approval.reason,
            "decided_at": approval.decided_at.isoformat(), "content_seen": approval.content_seen,
        },
        "job": _job_json(agent_jobs.latest_for_key(f"write_draft:{task_id}")),
        "change_requests": [
            {"id": r.id, "version": r.version, "reason": r.reason, "requested_by": r.requested_by, "created_at": r.created_at.isoformat(), "resolved": r.resolved_at is not None, "resolved_version": r.resolved_version}
            for r in change_requests.history(task_id)
        ],
        "recheck_job": _job_json(agent_jobs.latest_for_key(f"recheck_draft:{task_id}:{tasks.current_version(task_id)}")),
        "publish_job": _job_json(agent_jobs.latest_for_key(f"publish_wordpress:{task_id}")),
        "published": content.get("published"),
        "wordpress": None if (site := wordpress_repo.get_public(task.workspace_id)) is None else site.as_dict(),
        "cost": {"spent_usd": str(spent), "model_calls": calls},
        "log": tasks.log_lines(task_id),
    }


# -- what the page needs to pick from --


@router.get("/workspaces", dependencies=OWNER)
async def list_workspaces() -> dict:
    def read() -> list[dict]:
        with session_scope() as session:
            rows = session.scalars(select(Workspace).order_by(Workspace.id)).all()
            return [{"id": w.id, "name": w.name, "domain": w.domain} for w in rows]

    return {"workspaces": await asyncio.to_thread(read)}


@router.get("/diagnoses", dependencies=OWNER)
async def recent_diagnoses(limit: int = 20) -> dict:
    return {"diagnoses": await asyncio.to_thread(results.recent, max(1, min(limit, 100)))}


# -- planning --


@router.post("/workspaces/{workspace_id}/plan", status_code=202, dependencies=OWNER)
async def plan_diagnosis(workspace_id: int, body: PlanBody) -> dict:
    """Plan the tasks of a saved diagnosis. Asking again for the same diagnosis shares the job that is waiting, or adds no task."""
    await _need_workspace(workspace_id)
    if not await asyncio.to_thread(results.has_diagnosis, body.diagnosis_id):
        raise HTTPException(status_code=404, detail="We could not find this diagnosis.")
    job, created = await asyncio.to_thread(
        agent_jobs.enqueue, "plan", workspace_id, f"plan:{workspace_id}:{body.diagnosis_id}", {"diagnosis_id": body.diagnosis_id}
    )
    logger.info("Workspace %s: planning of diagnosis %s %s (job %s)", workspace_id, body.diagnosis_id, "queued" if created else "already queued", job.id)
    return {"job": _job_json(job), "created": created}


@router.get("/workspaces/{workspace_id}/tasks", dependencies=WORKSPACE)
async def list_tasks(workspace_id: int, status: str | None = None) -> dict:
    await _need_workspace(workspace_id)
    if status and status not in STATUS_NAMES:
        raise HTTPException(status_code=422, detail="Please choose a state from the list.")
    found = await asyncio.to_thread(tasks.list_for_workspace, workspace_id, status)
    jobs = await asyncio.to_thread(agent_jobs.list_for_workspace, workspace_id, 10)
    return {"tasks": [_summary(t) for t in found], "jobs": [_job_json(j) for j in jobs], "states": list(STATUS_NAMES)}


@router.get("/tasks/{task_id}", dependencies=TASK)
async def read_task(task_id: str) -> dict:
    return await asyncio.to_thread(_detail, task_id)


# -- fix tickets --


@router.post("/workspaces/{workspace_id}/fix-tickets", status_code=202, dependencies=[*WORKSPACE, *OWNER])
async def make_fix_tickets(workspace_id: int) -> dict:
    """
    Read the website of the company and make its fix tickets. A run takes one place of the day of the workspace and one of the total
    (the same limits as the other agent tools), and a second click while the first run is waiting shares it and takes no place.
    A ticket that is still open is not made twice (tasks.create_ticket says when an ended one is made again).
    """
    await _need_workspace(workspace_id)
    key = f"make_fix_tickets:{workspace_id}"
    waiting = await asyncio.to_thread(agent_jobs.latest_for_key, key)
    if waiting is not None and waiting.status in agent_jobs.ACTIVE:
        return {"job": _job_json(waiting), "created": False}
    await asyncio.to_thread(take_places, workspace_id)
    job, created = await asyncio.to_thread(agent_jobs.enqueue, "make_fix_tickets", workspace_id, key, {})
    if not created:
        await asyncio.to_thread(give_back_places, workspace_id)  # another click got there first: one run, one place
    logger.info("Workspace %s: fix tickets requested (job %s, %s)", workspace_id, job.id, "queued" if created else "already queued")
    return {"job": _job_json(job), "created": created}


# -- writing --


@router.post("/tasks/{task_id}/write", status_code=202, dependencies=TASK_OWNER)
async def request_draft(task_id: str) -> dict:
    """Ask for the draft of a proposed task. A second ask shares the job that is waiting. A task that has a draft is not written again."""
    task = await asyncio.to_thread(_task_or_404, task_id)
    if task.kind not in draft_writer.SUPPORTED_KINDS:
        raise HTTPException(status_code=422, detail="We cannot write this kind of task yet.")
    if task.status != task_states.PROPOSED:
        raise HTTPException(status_code=409, detail="This task already has a draft or has ended.")
    blocked = await asyncio.to_thread(_write_blocked, task)
    if blocked:
        raise HTTPException(status_code=422, detail=blocked)
    job, created = await asyncio.to_thread(
        agent_jobs.enqueue, "write_draft", task.workspace_id, f"write_draft:{task_id}", {"task_id": task_id}
    )
    logger.info("Task %s: draft requested (job %s, %s)", task_id, job.id, "queued" if created else "already queued")
    return {"job": _job_json(job), "created": created}


@router.post("/tasks/{task_id}/retry", status_code=202, dependencies=TASK_OWNER)
async def retry_task(task_id: str) -> dict:
    """Start again a task that failed while its draft was being written. Steps that were done are not done or paid for again."""
    task = await asyncio.to_thread(_task_or_404, task_id)
    if task.status != task_states.FAILED:
        job = await asyncio.to_thread(agent_jobs.latest_for_key, f"write_draft:{task_id}")
        if job is not None and job.status in agent_jobs.ACTIVE:
            return await asyncio.to_thread(_detail, task_id)  # a second click: the first one already started it
        raise HTTPException(status_code=409, detail="This task has not failed, so there is nothing to try again.")
    try:
        await asyncio.to_thread(tasks.reopen, task_id)
    except task_states.InvalidMove:
        raise HTTPException(status_code=409, detail="This task cannot be tried again. Make a new task instead.") from None
    blocked = await asyncio.to_thread(_write_blocked, tasks.get(task_id))
    if blocked:
        raise HTTPException(status_code=422, detail=blocked)
    job, created = await asyncio.to_thread(agent_jobs.enqueue, "write_draft", task.workspace_id, f"write_draft:{task_id}", {"task_id": task_id})
    logger.info("Task %s: tried again (job %s, %s)", task_id, job.id, "queued" if created else "already queued")
    return await asyncio.to_thread(_detail, task_id)


@router.put("/tasks/{task_id}/draft", dependencies=TASK_OWNER)
async def edit_draft(task_id: str, body: EditBody, person: Person = Depends(acting_person)) -> dict:
    """Save the words as a new version. The old version stays. The page must send the version it edited."""
    changes = {k: v for k, v in (("title", body.title), ("description", body.description), ("body", body.body)) if v is not None}
    if not changes:
        raise HTTPException(status_code=422, detail="Please change at least one part of the draft.")
    task = await asyncio.to_thread(_task_or_404, task_id)
    if (task.content or {}).get("ticket"):
        raise HTTPException(status_code=409, detail=TICKET_NOT_EDITABLE)
    try:
        await asyncio.to_thread(tasks.edit_draft, task_id, person.name, changes, body.base_version)
    except tasks.StaleVersion:
        raise HTTPException(status_code=409, detail=OLD_VERSION) from None
    except tasks.NoDraft:
        raise HTTPException(status_code=409, detail=NO_DRAFT) from None
    except task_states.InvalidMove:
        raise HTTPException(status_code=409, detail="This draft can no longer be changed.") from None
    return await asyncio.to_thread(_detail, task_id)


@router.post("/tasks/{task_id}/recheck", status_code=202, dependencies=TASK_OWNER)
async def recheck_task(task_id: str) -> dict:
    """
    Check the facts of the draft again after it was changed. This costs model calls, so it is for owners and it runs in the worker.
    When it is stored, the customer's change request is answered and the draft goes back to the customer. A second click shares the
    job of the same version.
    """
    task = await asyncio.to_thread(_task_or_404, task_id)
    if task.status not in tasks.EDITABLE_STATES or not (task.content or {}).get("draft"):
        raise HTTPException(status_code=409, detail="This draft can no longer be checked.")
    version = await asyncio.to_thread(tasks.current_version, task_id)
    asked = await asyncio.to_thread(change_requests.open_for, task_id)
    if asked is not None and asked.version >= version:
        raise HTTPException(status_code=409, detail=NEED_CHANGE_FIRST)
    job, created = await asyncio.to_thread(
        agent_jobs.enqueue, "recheck_draft", task.workspace_id, f"recheck_draft:{task_id}:{version}", {"task_id": task_id, "version": version}
    )
    logger.info("Task %s: fact check again requested for version %s (job %s, %s)", task_id, version, job.id, "queued" if created else "already queued")
    return await asyncio.to_thread(_detail, task_id)


# -- WordPress --


@router.get("/workspaces/{workspace_id}/wordpress", dependencies=WORKSPACE)
async def read_wordpress(workspace_id: int) -> dict:
    await _need_workspace(workspace_id)
    site = await asyncio.to_thread(wordpress_repo.get_public, workspace_id)
    return {"wordpress": site.as_dict() if site else None}


@router.put("/workspaces/{workspace_id}/wordpress", dependencies=WORKSPACE)
async def connect_wordpress(workspace_id: int, body: WordpressBody) -> dict:
    """Save the WordPress site of a company. The application password is encrypted and never returned."""
    await _need_workspace(workspace_id)
    try:
        site_url = wordpress.normalize_site_url(body.site_url)
        saved = await asyncio.to_thread(wordpress_repo.put, workspace_id, site_url, body.username, body.app_password, body.publish_status)
    except wordpress.WordPressError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except secret_box.SecretsKeyMissing as error:
        raise HTTPException(status_code=503, detail=str(error)) from None
    logger.info("Workspace %s: WordPress site %s connected", workspace_id, site_url)
    return {"wordpress": saved.as_dict()}


@router.delete("/workspaces/{workspace_id}/wordpress", dependencies=WORKSPACE)
async def disconnect_wordpress(workspace_id: int) -> dict:
    await _need_workspace(workspace_id)
    if not await asyncio.to_thread(wordpress_repo.delete, workspace_id):
        raise HTTPException(status_code=404, detail="No WordPress site is connected.")
    return {"wordpress": None}


@router.post("/tasks/{task_id}/publish", status_code=202, dependencies=TASK)
async def publish_task(task_id: str) -> dict:
    """Publish an approved task to the WordPress site of its company. Pressing twice shares one job. Nothing else can publish."""
    task = await asyncio.to_thread(_task_or_404, task_id)
    if (task.content or {}).get("ticket"):
        raise HTTPException(status_code=409, detail=TICKET_NOT_A_POST)  # its text is code, and the plugin applies it
    if task.status == task_states.EXECUTED:
        return await asyncio.to_thread(_detail, task_id)  # already published: the answer is what was stored
    if task.status != task_states.APPROVED:
        raise HTTPException(status_code=409, detail="Only an approved draft can be published.")
    if await asyncio.to_thread(wordpress_repo.get_public, task.workspace_id) is None:
        raise HTTPException(status_code=422, detail="Connect a WordPress site to this company first.")
    job, created = await asyncio.to_thread(agent_jobs.enqueue, "publish_wordpress", task.workspace_id, f"publish_wordpress:{task_id}", {"task_id": task_id})
    logger.info("Task %s: publish requested (job %s, %s)", task_id, job.id, "queued" if created else "already queued")
    return await asyncio.to_thread(_detail, task_id)


# -- deciding --


async def _decide(task_id: str, decision: str, person: Person, version: int, reason: str | None = None) -> dict:
    await asyncio.to_thread(_task_or_404, task_id)
    try:
        _, created = await asyncio.to_thread(tasks.decide, task_id, person.name, decision, reason, version, person.user_id)
    except tasks.RejectionNeedsReason:
        raise HTTPException(status_code=422, detail=NEED_REASON) from None
    except tasks.StaleVersion:
        raise HTTPException(status_code=409, detail=OLD_VERSION) from None
    except tasks.ChangeRequested:
        raise HTTPException(status_code=409, detail=ASKED_OPEN) from None
    except tasks.AlreadyDecided:
        raise HTTPException(status_code=409, detail="This task already has the other decision.") from None
    except task_states.InvalidMove:
        raise HTTPException(status_code=409, detail="This task is not waiting for a decision.") from None
    logger.info("Task %s: %s (%s)", task_id, decision, "recorded" if created else "was already recorded")
    return await asyncio.to_thread(_detail, task_id)


@router.post("/tasks/{task_id}/approve", dependencies=TASK)
async def approve(task_id: str, body: ApproveBody, request: Request, person: Person = Depends(acting_person), x_admin_token: str | None = Header(default=None)) -> dict:
    task = await asyncio.to_thread(_task_or_404, task_id)
    draft = (task.content or {}).get("draft")
    if isinstance(draft, dict) and draft_writer.open_fact_markers(draft):
        raise HTTPException(status_code=422, detail=NEED_FACTS)
    if isinstance(draft, dict) and draft.get("check_stale"):
        raise HTTPException(status_code=422, detail=NEED_FRESH_CHECK)
    # Only the team may say "I checked every claim myself". A customer cannot confirm for the team.
    user = await current_user(request)
    team = token_is_valid(x_admin_token) or (user is not None and user.is_owner)
    if isinstance(draft, dict) and draft.get("unsupported_claims") and not (body.confirmed_unsupported_claims and team):
        raise HTTPException(status_code=422, detail=NEED_CHECK)
    result = await _decide(task_id, "approved", person, body.version)
    approved = await asyncio.to_thread(tasks.get, task_id)
    if approved.status == task_states.APPROVED:
        await asyncio.to_thread(fix_apply.queue, approved)
    return result


@router.post("/tasks/{task_id}/reject", dependencies=TASK)
async def reject(task_id: str, body: RejectBody, person: Person = Depends(acting_person)) -> dict:
    if not body.reason.strip():
        raise HTTPException(status_code=422, detail=NEED_REASON)
    return await _decide(task_id, "rejected", person, body.version, body.reason)
