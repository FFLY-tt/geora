"""
What a customer asked to change in a draft. One request is open per task (a unique index), so a second click or a retry of the browser
returns the first one. The team answers it by changing the draft and checking the facts again, which resolves the request.
"""

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from shared import task_states
from shared.db.models import ChangeRequest, Task
from shared.db.session import session_scope


class NotWaiting(Exception):
    """The task is not waiting for a decision, so nothing can be asked of it."""


class OldDraft(Exception):
    """The draft is at another version now than the one the customer looked at."""


@dataclass(frozen=True)
class ChangeRequestView:
    id: int
    task_id: str
    version: int
    reason: str
    requested_by: str
    created_at: datetime
    resolved_at: datetime | None
    resolved_version: int | None


def _view(row: ChangeRequest) -> ChangeRequestView:
    return ChangeRequestView(row.id, row.task_id, row.version, row.reason, row.requested_by, row.created_at, row.resolved_at, row.resolved_version)


def request(task_id: str, version: int, reason: str, requested_by: str, user_id: int | None) -> tuple[ChangeRequestView, bool]:
    """Add the request, or return the one that is still open. Returns (request, created). A unique index decides a race."""
    reason = " ".join((reason or "").split())
    if not reason:
        raise ValueError("A change request needs a reason")
    with session_scope() as session:
        # The task row is locked, so a decision and a request on the same task cannot both succeed.
        task = session.scalars(select(Task).where(Task.id == task_id).with_for_update()).one()
        if task.status != task_states.AWAITING_APPROVAL:
            raise NotWaiting(task_id)
        from shared.db.repositories import tasks as tasks_repo

        if tasks_repo._current_version(session, task_id) != version:
            raise OldDraft(task_id)
        inserted = session.scalars(
            insert(ChangeRequest)
            .values(task_id=task_id, version=version, reason=reason, requested_by=requested_by, user_id=user_id)
            .on_conflict_do_nothing(index_elements=["task_id"], index_where=ChangeRequest.resolved_at.is_(None))
            .returning(ChangeRequest)
        ).first()
        if inserted is not None:
            return _view(inserted), True
        return _view(session.scalars(select(ChangeRequest).where(ChangeRequest.task_id == task_id, ChangeRequest.resolved_at.is_(None))).one()), False


def open_for(task_id: str) -> ChangeRequestView | None:
    with session_scope() as session:
        row = session.scalars(select(ChangeRequest).where(ChangeRequest.task_id == task_id, ChangeRequest.resolved_at.is_(None))).first()
        return _view(row) if row else None


def open_task_ids(workspace_id: int) -> set[str]:
    from shared.db.models import Task

    with session_scope() as session:
        return set(session.scalars(select(ChangeRequest.task_id).join(Task, Task.id == ChangeRequest.task_id).where(Task.workspace_id == workspace_id, ChangeRequest.resolved_at.is_(None))))


def history(task_id: str) -> list[ChangeRequestView]:
    with session_scope() as session:
        return [_view(r) for r in session.scalars(select(ChangeRequest).where(ChangeRequest.task_id == task_id).order_by(ChangeRequest.id))]


def resolve(task_id: str, version: int) -> bool:
    """Close the open request of a task with the version that answers it. Only a newer version than the one the customer saw answers it. False when none was closed."""
    with session_scope() as session:
        done = session.execute(
            update(ChangeRequest).where(ChangeRequest.task_id == task_id, ChangeRequest.resolved_at.is_(None), ChangeRequest.version < version)
            .values(resolved_at=datetime.now(timezone.utc), resolved_version=version)
        )
        return done.rowcount > 0


def add_line(task_id: str, line: str) -> bool:
    """Add one more line to the reason of the open request, once: the same line twice changes nothing. False when no request is open."""
    line = " ".join((line or "").split())
    with session_scope() as session:
        row = session.scalars(select(ChangeRequest).where(ChangeRequest.task_id == task_id, ChangeRequest.resolved_at.is_(None)).with_for_update()).first()
        if row is None:
            return False
        if line and line not in row.reason.split("\n"):
            row.reason = f"{row.reason}\n{line}"
        return True
