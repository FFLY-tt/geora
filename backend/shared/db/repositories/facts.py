"""The fact library of a workspace and its brand voice. One fact per (workspace, field); every fact has a source."""

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from shared.db.models import BrandVoice, WorkspaceFact
from shared.db.session import session_scope


class FactInvalid(ValueError):
    """A fact or a voice is not complete. The message is plain and safe to show."""


@dataclass(frozen=True)
class Fact:
    workspace_id: int
    field: str
    value: str
    source: str
    checked_at: datetime
    added_by: str


@dataclass(frozen=True)
class Voice:
    workspace_id: int
    tone: str
    use_words: list
    avoid_words: list
    example: str


def _fact(row: WorkspaceFact) -> Fact:
    return Fact(row.workspace_id, row.field, row.value, row.source, row.checked_at, row.added_by)


def _clean(text: object, name: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise FactInvalid(f"{name} is needed")
    return " ".join(text.split())


def put_fact(workspace_id: int, field: str, value: str, source: str, added_by: str) -> tuple[Fact, bool]:
    """
    Add a fact, or replace the value of the field when it exists. The check time is set to now: whoever writes a fact
    says it is true today. Returns (fact, created). Safe to repeat: the same call twice leaves one row.
    """
    field, value, source, added_by = _clean(field, "field").lower(), _clean(value, "value"), _clean(source, "source"), _clean(added_by, "added_by")
    now = datetime.now(timezone.utc)
    with session_scope() as session:
        existing = session.scalars(select(WorkspaceFact.id).where(WorkspaceFact.workspace_id == workspace_id, WorkspaceFact.field == field)).first()
        statement = insert(WorkspaceFact).values(
            workspace_id=workspace_id, field=field, value=value, source=source, added_by=added_by, checked_at=now, updated_at=now,
        )
        row = session.scalars(
            statement.on_conflict_do_update(
                index_elements=["workspace_id", "field"],
                set_={"value": value, "source": source, "added_by": added_by, "checked_at": now, "updated_at": now},
            ).returning(WorkspaceFact)
        ).one()
        return _fact(row), existing is None


def get_fact(workspace_id: int, field: str) -> Fact | None:
    with session_scope() as session:
        row = session.scalars(select(WorkspaceFact).where(WorkspaceFact.workspace_id == workspace_id, WorkspaceFact.field == field.strip().lower())).first()
        return _fact(row) if row else None


def list_facts(workspace_id: int) -> list[Fact]:
    with session_scope() as session:
        rows = session.scalars(select(WorkspaceFact).where(WorkspaceFact.workspace_id == workspace_id).order_by(WorkspaceFact.field)).all()
        return [_fact(row) for row in rows]


def delete_fact(workspace_id: int, field: str) -> bool:
    """True when a fact was removed."""
    with session_scope() as session:
        row = session.scalars(select(WorkspaceFact).where(WorkspaceFact.workspace_id == workspace_id, WorkspaceFact.field == field.strip().lower())).first()
        if row is None:
            return False
        session.delete(row)
        return True


def _words(values: object, name: str) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise FactInvalid(f"{name} must be a list of words")
    return [" ".join(v.split()) for v in values if v.strip()]


def put_voice(workspace_id: int, tone: str, use_words: list | None, avoid_words: list | None, example: str) -> Voice:
    """Set the brand voice of a workspace, replacing the one before."""
    tone, example = " ".join((tone or "").split()), (example or "").strip()
    use, avoid = _words(use_words, "use_words"), _words(avoid_words, "avoid_words")
    if not (tone or use or avoid or example):
        raise FactInvalid("The brand voice is empty")
    overlap = {w.lower() for w in use} & {w.lower() for w in avoid}
    if overlap:
        raise FactInvalid(f"A word cannot be both used and avoided: {', '.join(sorted(overlap))}")
    now = datetime.now(timezone.utc)
    with session_scope() as session:
        row = session.scalars(
            insert(BrandVoice).values(workspace_id=workspace_id, tone=tone, use_words=use, avoid_words=avoid, example=example, updated_at=now)
            .on_conflict_do_update(
                index_elements=["workspace_id"],
                set_={"tone": tone, "use_words": use, "avoid_words": avoid, "example": example, "updated_at": now},
            ).returning(BrandVoice)
        ).one()
        return Voice(row.workspace_id, row.tone, list(row.use_words), list(row.avoid_words), row.example)


def get_voice(workspace_id: int) -> Voice | None:
    with session_scope() as session:
        row = session.get(BrandVoice, workspace_id)
        return Voice(row.workspace_id, row.tone, list(row.use_words), list(row.avoid_words), row.example) if row else None
