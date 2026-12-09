"""
Tasks of the digital employee: the task row, its steps, the approval and the log. Every change of state goes
through `move`, which checks shared/task_states.py under a row lock, so two workers cannot take a task along
two different paths.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from shared import task_states
from shared.db.models import TASK_SOURCE_KEY_WHERE, Approval, ChangeRequest, Task, TaskLog, TaskStep, TaskVersion
from shared.db.session import session_scope

logger = logging.getLogger(__name__)

# How long a worker owns a step it started. A worker that died leaves the step to the next one after this.
STEP_LEASE = timedelta(minutes=15)


class AlreadyDecided(Exception):
    """The task already has a decision, and it is the other one."""


class TaskNotFound(Exception):
    pass


class RejectionNeedsReason(Exception):
    """A rejection must say why."""


class StaleVersion(Exception):
    """The person looked at an older version of the draft than the one the task has now."""

    def __init__(self, task_id: str, current: int):
        super().__init__(f"Task {task_id} is at version {current}")
        self.task_id, self.current = task_id, current


class ChangeRequested(Exception):
    """A customer asked for changes and the team has not answered yet, so the draft cannot be decided."""


class NoDraft(Exception):
    """The task has no draft to edit."""


@dataclass(frozen=True)
class TaskView:
    """A copy of a task row, safe to use after the session is closed."""

    id: str
    workspace_id: int
    kind: str
    title: str
    status: str
    content: dict
    failure_reason: str | None


@dataclass(frozen=True)
class StepView:
    task_id: str
    step: str
    status: str
    attempts: int
    output: dict | None
    skills: list
    error: str | None


@dataclass(frozen=True)
class ApprovalView:
    task_id: str
    approver: str
    decision: str
    content_seen: dict
    decided_at: datetime
    reason: str | None = None
    user_id: int | None = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _task(row: Task) -> TaskView:
    return TaskView(row.id, row.workspace_id, row.kind, row.title, row.status, dict(row.content or {}), row.failure_reason)


def _step(row: TaskStep) -> StepView:
    return StepView(row.task_id, row.step, row.status, row.attempts, row.output, list(row.skills or []), row.error)


def _add_log(session, task_id: str, event: str, message: str, details: dict | None) -> None:
    session.add(TaskLog(task_id=task_id, event=event, message=message, details=details or {}))
    logger.info("Task %s: %s %s", task_id, event, message)


def log(task_id: str, event: str, message: str = "", details: dict | None = None) -> None:
    """Add a line to the log of a task. The line is also written to the process log with the task id."""
    with session_scope() as session:
        _add_log(session, task_id, event, message, details)


def log_lines(task_id: str) -> list[dict]:
    with session_scope() as session:
        rows = session.scalars(select(TaskLog).where(TaskLog.task_id == task_id).order_by(TaskLog.id)).all()
        return [{"event": r.event, "message": r.message, "details": r.details} for r in rows]


def create(kind: str, workspace_id: int, title: str = "", content: dict | None = None) -> TaskView:
    """A task always belongs to a workspace: its spending is counted against the monthly cap of that workspace."""
    if not isinstance(workspace_id, int) or isinstance(workspace_id, bool):
        raise ValueError("A task must belong to a workspace")
    task_id = str(uuid.uuid4())
    with session_scope() as session:
        row = Task(id=task_id, kind=kind, title=title, workspace_id=workspace_id, content=content or {}, status=task_states.PROPOSED)
        session.add(row)
        session.flush()
        _add_log(session, task_id, "created", f"{kind} {title}".strip(), None)
        return _task(row)


def get(task_id: str) -> TaskView:
    with session_scope() as session:
        row = session.get(Task, task_id)
        if row is None:
            raise TaskNotFound(task_id)
        return _task(row)


def _locked(session, task_id: str) -> Task:
    row = session.scalars(select(Task).where(Task.id == task_id).with_for_update()).first()
    if row is None:
        raise TaskNotFound(task_id)
    return row


def _move(session, row: Task, wanted: str, reason: str | None = None) -> None:
    if not task_states.can_move(row.status, wanted):
        raise task_states.InvalidMove(row.id, row.status, wanted)
    _add_log(session, row.id, "moved", f"{row.status} -> {wanted}", {"from": row.status, "to": wanted})
    row.status, row.updated_at = wanted, _utcnow()
    if wanted == task_states.FAILED:
        row.failure_reason = reason


def move(task_id: str, wanted: str, reason: str | None = None) -> TaskView:
    """Move the task to `wanted`. Raises InvalidMove when the path is not allowed. `reason` is for failed."""
    with session_scope() as session:
        row = _locked(session, task_id)
        _move(session, row, wanted, reason)
        return _task(row)


def fail(task_id: str, reason: str) -> TaskView:
    """End the task as failed with one plain sentence. A task that is already final stays as it is."""
    with session_scope() as session:
        row = _locked(session, task_id)
        if row.status in task_states.FINAL_STATES:
            return _task(row)
        _move(session, row, task_states.FAILED, reason)
        return _task(row)


def update_content(task_id: str, content: dict) -> TaskView:
    """Replace the draft. Not allowed once the task is final. An approval keeps its own copy of what was seen."""
    with session_scope() as session:
        row = _locked(session, task_id)
        if row.status in task_states.FINAL_STATES:
            raise task_states.InvalidMove(task_id, row.status, "edited")
        row.content, row.updated_at = dict(content), _utcnow()
        _add_log(session, task_id, "content_changed", "", None)
        return _task(row)


# -- steps --


def claim_step(task_id: str, step: str, now: datetime | None = None) -> tuple[str, StepView]:
    """
    Take a step to run. Returns ("run", step) when the caller owns it now, ("done", step) when it was finished before
    (its stored output is to be used), or ("busy", step) when another worker holds it. A step that failed is taken
    again, with its count of tries kept.
    """
    now = now or _utcnow()
    with session_scope() as session:
        inserted = session.scalars(
            insert(TaskStep).values(task_id=task_id, step=step, status="running", lease_until=now + STEP_LEASE)
            .on_conflict_do_nothing(index_elements=["task_id", "step"]).returning(TaskStep)
        ).first()
        if inserted is not None:
            return "run", _step(inserted)
        row = session.scalars(select(TaskStep).where(TaskStep.task_id == task_id, TaskStep.step == step).with_for_update()).one()
        if row.status == "done":
            return "done", _step(row)
        if row.status == "running" and row.lease_until and row.lease_until > now:
            return "busy", _step(row)
        row.status, row.lease_until, row.updated_at = "running", now + STEP_LEASE, now
        return "run", _step(row)


def finish_step(task_id: str, step: str, output: dict, skills: list[dict]) -> None:
    with session_scope() as session:
        row = session.scalars(select(TaskStep).where(TaskStep.task_id == task_id, TaskStep.step == step).with_for_update()).one()
        row.status, row.output, row.skills, row.error, row.lease_until, row.updated_at = "done", output, skills, None, None, _utcnow()
        _add_log(session, task_id, "step_done", step, {"skills": skills})


def fail_step(task_id: str, step: str, error: str, skills: list[dict]) -> StepView:
    """Count one failed try of a step and keep the error text. Returns the step with its new count."""
    with session_scope() as session:
        row = session.scalars(select(TaskStep).where(TaskStep.task_id == task_id, TaskStep.step == step).with_for_update()).one()
        row.status, row.attempts, row.error, row.skills = "failed", row.attempts + 1, error, skills
        row.lease_until, row.updated_at = None, _utcnow()
        _add_log(session, task_id, "step_failed", step, {"attempt": row.attempts, "error": error})
        return _step(row)


def get_step(task_id: str, step: str) -> StepView | None:
    with session_scope() as session:
        row = session.get(TaskStep, (task_id, step))
        return _step(row) if row else None


# -- approvals --


def decide(task_id: str, approver: str, decision: str, reason: str | None = None, version: int | None = None, user_id: int | None = None) -> tuple[ApprovalView, bool]:
    """
    Record the decision of a person and move the task. The task must be awaiting_approval. A copy of its content
    at this moment is stored with the decision. Deciding the same thing twice returns the first record and
    changes nothing (second value False); the other decision raises AlreadyDecided. A rejection needs a reason
    (RejectionNeedsReason). When `version` is given and the draft is at another version now, nothing is decided
    (StaleVersion), so a person never decides on a draft they have not seen.
    """
    wanted = task_states.APPROVED if decision == "approved" else task_states.REJECTED
    reason = " ".join((reason or "").split()) or None
    if decision == "rejected" and not reason:
        raise RejectionNeedsReason(task_id)
    with session_scope() as session:
        row = _locked(session, task_id)
        existing = session.scalars(select(Approval).where(Approval.task_id == task_id)).first()
        if existing is not None:
            if existing.decision != decision:
                raise AlreadyDecided(task_id)
            return _approval(existing), False
        if version is not None and _current_version(session, task_id) != version:
            raise StaleVersion(task_id, _current_version(session, task_id))
        if session.scalars(select(ChangeRequest.id).where(ChangeRequest.task_id == task_id, ChangeRequest.resolved_at.is_(None))).first() is not None:
            raise ChangeRequested(task_id)
        _move(session, row, wanted)
        approval = Approval(task_id=task_id, approver=approver, user_id=user_id, decision=decision, content_seen=dict(row.content or {}), reason=reason if decision == "rejected" else None)
        session.add(approval)
        session.flush()
        _add_log(session, task_id, "decided", f"{decision} by {approver}", {"approver": approver, "decision": decision, "reason": approval.reason})
        return _approval(approval), True


def get_approval(task_id: str) -> ApprovalView | None:
    with session_scope() as session:
        row = session.scalars(select(Approval).where(Approval.task_id == task_id)).first()
        return _approval(row) if row else None


def _approval(row: Approval) -> ApprovalView:
    return ApprovalView(row.task_id, row.approver, row.decision, row.content_seen, row.decided_at, row.reason, row.user_id)


def release_step(task_id: str, step: str, error: str, skills: list[dict]) -> None:
    """Give a step back without counting a try: it did not fail, it was not allowed to run or was stopped on purpose."""
    with session_scope() as session:
        row = session.scalars(select(TaskStep).where(TaskStep.task_id == task_id, TaskStep.step == step).with_for_update()).one()
        row.status, row.error, row.skills, row.lease_until, row.updated_at = "failed", error, skills, None, _utcnow()
        _add_log(session, task_id, "step_stopped", step, {"error": error})


def create_planned(workspace_id: int, planned: list[dict]) -> tuple[list[TaskView], int]:
    """
    Add tasks made by planning. Each item has kind, title, content and source_key. A task whose source_key already exists in
    the workspace is skipped, so planning the same diagnosis again adds nothing, even when two requests run at once (a unique
    index decides). Returns (the tasks that were added, how many already existed).
    """
    if not isinstance(workspace_id, int) or isinstance(workspace_id, bool):
        raise ValueError("A task must belong to a workspace")
    added: list[TaskView] = []
    with session_scope() as session:
        for item in planned:
            task_id = str(uuid.uuid4())
            row = session.scalars(
                insert(Task).values(
                    id=task_id, workspace_id=workspace_id, kind=item["kind"], title=item["title"], content=item["content"],
                    status=task_states.PROPOSED, source_key=item["source_key"],
                ).on_conflict_do_nothing(
                    index_elements=["workspace_id", "source_key"], index_where=text(TASK_SOURCE_KEY_WHERE)
                ).returning(Task)
            ).first()
            if row is not None:
                _add_log(session, task_id, "created", f"{item['kind']} planned from {item['source_key']}", None)
                added.append(_task(row))
    return added, len(planned) - len(added)


# A ticket in one of these states has ended. The same states are left out of the unique index (models.TASK_SOURCE_KEY_WHERE).
ENDED_TICKET_STATES = (task_states.VERIFIED, task_states.MEASURED, task_states.REJECTED, task_states.FAILED)
CAME_BACK = "Came back: "


def _moment(value) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _remake(previous: Task, content: dict) -> tuple[bool, bool]:
    """
    (make a new ticket?, did the problem come back?) after the last ticket for the same page and type ended.
    - verified: yes, when the problem was seen after the check passed. An older reading (the kept tickets of the day) does not count.
    - rejected: yes only when what we found is different now. The same finding stays rejected, because the customer decided.
    - failed: yes.
    """
    old = (previous.content or {}).get("ticket") or {}
    before = (content.get("ticket") or {}).get("before") or {}
    if previous.status == task_states.REJECTED:
        was = (old.get("before") or {}).get("evidence")
        return bool(was and before.get("evidence") and was != before["evidence"]), False
    if previous.status in (task_states.VERIFIED, task_states.MEASURED):
        passed, seen = _moment((old.get("verification") or {}).get("checked_at")), _moment(before.get("checked_at"))
        later = passed is not None and seen is not None and seen > passed
        return later, later
    return True, False


def create_ticket(workspace_id: int, kind: str, title: str, content: dict, source_key: str) -> TaskView | None:
    """
    Add one fix ticket that is ready for the customer (awaiting approval), in one step. None when nothing is added: a ticket for the
    same page and type is still open, or the last one ended and there is no reason to ask again (_remake). A problem that came back
    after it was verified gets a title that says so. Two runs at once add one ticket: the unique index decides. The log keeps the
    same moves as a task that was written by hand, so its history reads the same.
    """
    if not isinstance(workspace_id, int) or isinstance(workspace_id, bool):
        raise ValueError("A task must belong to a workspace")
    task_id = str(uuid.uuid4())
    with session_scope() as session:
        # The rows are locked, so a check that passes at the same moment cannot slip between this reading and the insert.
        earlier = session.scalars(
            select(Task).where(Task.workspace_id == workspace_id, Task.source_key == source_key).order_by(Task.created_at, Task.id).with_for_update()
        ).all()
        if any(row.status not in ENDED_TICKET_STATES for row in earlier):
            return None
        if earlier:
            make, came_back = _remake(earlier[-1], content)
            if not make:
                return None
            if came_back:
                title = CAME_BACK + title
                content = {**content, "draft": {**(content.get("draft") or {}), "title": title}}
        row = session.scalars(
            insert(Task).values(
                id=task_id, workspace_id=workspace_id, kind=kind, title=title, content=content, status=task_states.AWAITING_APPROVAL, source_key=source_key,
            ).on_conflict_do_nothing(index_elements=["workspace_id", "source_key"], index_where=text(TASK_SOURCE_KEY_WHERE)).returning(Task)
        ).first()
        if row is None:
            return None
        _add_log(session, task_id, "created", f"{kind} made from {source_key}", {"after": earlier[-1].id} if earlier else None)
        for before, after in ((task_states.PROPOSED, task_states.DRAFTED), (task_states.DRAFTED, task_states.AWAITING_APPROVAL)):
            _add_log(session, task_id, "moved", f"{before} -> {after}", {"from": before, "to": after})
        return _task(row)


def mark_executed(task_id: str, who: str) -> tuple[TaskView, bool]:
    """
    The customer says the approved change is made. Moves approved to executed. Saying it twice changes nothing (second value False).
    Raises InvalidMove for a task that is not approved and not already past that point.
    """
    with session_scope() as session:
        row = _locked(session, task_id)
        if row.status in (task_states.EXECUTED, task_states.VERIFIED, task_states.MEASURED):
            return _task(row), False
        _move(session, row, task_states.EXECUTED)
        _add_log(session, task_id, "executed", f"change made by {who}", {"by": who})
        return _task(row), True


def record_verification(task_id: str, verification: dict) -> TaskView:
    """
    Store the result of looking at the live page of a ticket. `verification` holds passed, reason, checked_at, after. A check that
    passed moves executed to verified. A check that failed leaves the task executed, with the reason, so the customer can check again.
    The number of checks is counted here, under the lock of the task, so two checks at once are counted both.
    """
    with session_scope() as session:
        row = _locked(session, task_id)
        ticket = dict((row.content or {}).get("ticket") or {})
        if not ticket:
            raise NoDraft(task_id)
        if row.status == task_states.VERIFIED:
            return _task(row)
        previous = ticket.get("verification") or {}
        ticket["verification"] = {**verification, "checks": int(previous.get("checks") or 0) + 1}
        row.content, row.updated_at = {**(row.content or {}), "ticket": ticket}, _utcnow()
        if verification["passed"]:
            _move(session, row, task_states.VERIFIED)
            _add_log(session, task_id, "verified", verification.get("after") or "", {"checked_at": verification["checked_at"]})
        else:
            _add_log(session, task_id, "verification_failed", verification.get("reason") or "", {"checked_at": verification["checked_at"]})
        return _task(row)


def update_ticket(task_id: str, **fields) -> TaskView:
    """Set fields on the ticket part of a task (how it is applied, a note for the customer). Not allowed once the task is final."""
    with session_scope() as session:
        row = _locked(session, task_id)
        ticket = dict((row.content or {}).get("ticket") or {})
        if not ticket:
            raise NoDraft(task_id)
        if row.status in task_states.FINAL_STATES:
            raise task_states.InvalidMove(task_id, row.status, "edited")
        ticket.update(fields)
        row.content, row.updated_at = {**(row.content or {}), "ticket": ticket}, _utcnow()
        _add_log(session, task_id, "ticket_changed", ", ".join(sorted(fields)), None)
        return _task(row)


def verified_tickets(workspace_id: int, kind: str) -> list[tuple[TaskView, ApprovalView, datetime]]:
    """
    The tickets whose change was found on the live page, each with its approval and the time of its newest verified log line,
    newest first. One query for all of them. A ticket without an approval or without that line is left out.
    """
    when = select(TaskLog.task_id, func.max(TaskLog.id).label("line")).where(TaskLog.event == "verified").group_by(TaskLog.task_id).subquery()
    query = (
        select(Task, Approval, TaskLog.created_at)
        .join(Approval, Approval.task_id == Task.id)
        .join(when, when.c.task_id == Task.id)
        .join(TaskLog, TaskLog.id == when.c.line)
        .where(Task.workspace_id == workspace_id, Task.kind == kind, Task.status.in_((task_states.VERIFIED, task_states.MEASURED)), Approval.decision == "approved")
        .order_by(TaskLog.created_at.desc(), Task.id)
    )
    with session_scope() as session:
        return [(_task(task), _approval(approval), at) for task, approval, at in session.execute(query)]


# -- listing, and the versions of a draft --


def list_for_workspace(workspace_id: int, status: str | None = None, limit: int = 200, kind: str | None = None, without_kind: str | None = None) -> list[TaskView]:
    """The tasks of a workspace, newest change first. `status` keeps only that state, `kind` only that type, `without_kind` all other types."""
    with session_scope() as session:
        query = select(Task).where(Task.workspace_id == workspace_id)
        if status:
            query = query.where(Task.status == status)
        if kind:
            query = query.where(Task.kind == kind)
        if without_kind:
            query = query.where(Task.kind != without_kind)
        rows = session.scalars(query.order_by(Task.updated_at.desc(), Task.id).limit(limit)).all()
        return [_task(r) for r in rows]


def _current_version(session, task_id: str) -> int:
    """The newest version number of the draft. A draft that was never edited is version 1."""
    return session.scalar(select(func.max(TaskVersion.version)).where(TaskVersion.task_id == task_id)) or 1


def current_version(task_id: str) -> int:
    with session_scope() as session:
        return _current_version(session, task_id)


def list_versions(task_id: str) -> list[dict]:
    """The saved versions, oldest first: {version, created_by, created_at}. Empty until the first edit."""
    with session_scope() as session:
        rows = session.scalars(select(TaskVersion).where(TaskVersion.task_id == task_id).order_by(TaskVersion.version)).all()
        return [{"version": r.version, "created_by": r.created_by, "created_at": r.created_at.isoformat()} for r in rows]


def get_version(task_id: str, version: int) -> dict | None:
    with session_scope() as session:
        row = session.get(TaskVersion, (task_id, version))
        return dict(row.draft) if row else None


EDITABLE_FIELDS = ("title", "description", "body")
EDITABLE_STATES = (task_states.DRAFTED, task_states.AWAITING_APPROVAL)


def edit_draft(task_id: str, editor: str, changes: dict, base_version: int) -> tuple[TaskView, int]:
    """
    Save the words of the draft as a new version and keep the old one. `changes` may hold title, description and body.
    `base_version` is the version the person edited: when the draft has moved on (another person saved first) nothing is
    saved and StaleVersion is raised. Allowed only while the task is drafted or awaiting approval. The first edit also
    stores the writer's own draft as version 1. Returns (task, the new version number).
    """
    with session_scope() as session:
        row = _locked(session, task_id)
        if row.status not in EDITABLE_STATES:
            raise task_states.InvalidMove(task_id, row.status, "edited")
        draft = (row.content or {}).get("draft")
        if not draft:
            raise NoDraft(task_id)
        current = _current_version(session, task_id)
        if base_version != current:
            raise StaleVersion(task_id, current)
        if current == 1 and session.get(TaskVersion, (task_id, 1)) is None:
            session.add(TaskVersion(task_id=task_id, version=1, draft=dict(draft), created_by="writer"))
        new_draft = {**draft, **{k: v for k, v in changes.items() if k in EDITABLE_FIELDS}, "edited": True, "check_stale": True}
        version = current + 1
        session.add(TaskVersion(task_id=task_id, version=version, draft=new_draft, created_by=editor))
        row.content, row.updated_at = {**(row.content or {}), "draft": new_draft}, _utcnow()
        _add_log(session, task_id, "draft_edited", f"version {version} by {editor}", {"version": version, "editor": editor})
        return _task(row), version


def published_at(task_id: str) -> datetime | None:
    """When the page of a task went live: the time of the newest published line in its log. None when the log has none."""
    with session_scope() as session:
        return session.scalar(select(TaskLog.created_at).where(TaskLog.task_id == task_id, TaskLog.event == "published").order_by(TaskLog.id.desc()).limit(1))


def save_check(task_id: str, version: int, checked: dict) -> bool:
    """
    Store a new fact check on the draft of a task, and on its saved version. `checked` holds claims, unsupported and check_method.
    Nothing is saved (False) when the draft has moved on to another version since the check began, so a check never lands on words it
    did not read.
    """
    with session_scope() as session:
        row = _locked(session, task_id)
        draft = (row.content or {}).get("draft")
        if not draft or row.status not in EDITABLE_STATES or _current_version(session, task_id) != version:
            return False
        fresh = {**draft, "check_stale": False, "claims_checked": checked["claims"], "unsupported_claims": checked["unsupported"], "check_method": checked["check_method"]}
        row.content, row.updated_at = {**(row.content or {}), "draft": fresh}, _utcnow()
        saved = session.get(TaskVersion, (task_id, version))
        if saved is not None:
            saved.draft = {**saved.draft, "check_stale": False, "claims_checked": fresh["claims_checked"], "unsupported_claims": fresh["unsupported_claims"], "check_method": fresh["check_method"]}
        _add_log(session, task_id, "draft_rechecked", f"{len(checked['unsupported'])} claims without a fact", {"version": version})
        return True


# -- trying again --


def _failed_from(session, task_id: str) -> str | None:
    """The state the task was in when it failed, read from the newest move to failed in its log."""
    lines = session.scalars(select(TaskLog).where(TaskLog.task_id == task_id, TaskLog.event == "moved").order_by(TaskLog.id.desc())).all()
    for line in lines:
        if (line.details or {}).get("to") == task_states.FAILED:
            return (line.details or {}).get("from")
    return None


def can_retry(task_id: str) -> bool:
    """True for a task that failed while its draft was being written. Failing later has no step to do again."""
    with session_scope() as session:
        row = session.get(Task, task_id)
        return row is not None and row.status == task_states.FAILED and _failed_from(session, task_id) == task_states.PROPOSED


def reopen(task_id: str) -> TaskView:
    """
    Take a task that failed while its draft was being written back to proposed, so the work can start again. Steps that are
    done stay done and are not paid for again. A step that failed gets its three tries back. The log keeps its history.
    Raises InvalidMove for any other task.
    """
    with session_scope() as session:
        row = _locked(session, task_id)
        if row.status != task_states.FAILED or _failed_from(session, task_id) != task_states.PROPOSED:
            raise task_states.InvalidMove(task_id, row.status, "tried again")
        session.execute(update(TaskStep).where(TaskStep.task_id == task_id, TaskStep.status == "failed").values(attempts=0, lease_until=None))
        _add_log(session, task_id, "retried", f"{row.status} -> {task_states.PROPOSED}", {"from": row.status, "to": task_states.PROPOSED, "was": row.failure_reason})
        row.status, row.failure_reason, row.updated_at = task_states.PROPOSED, None, _utcnow()
        return _task(row)
