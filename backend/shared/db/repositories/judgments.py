"""Cached model judgments."""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from shared.db.models import Judgment
from shared.db.session import session_scope


def get_judgment(namespace: str, cache_key: str, now: datetime | None = None) -> dict | None:
    """The stored result, or None when there is none or it has expired (expires_at is checked here)."""
    with session_scope() as session:
        row = session.scalars(
            select(Judgment).where(Judgment.namespace == namespace, Judgment.cache_key == cache_key)
        ).first()
        if row is None:
            return None
        if row.expires_at is not None and row.expires_at <= (now or datetime.now(timezone.utc)):
            return None
        return row.result


def add_judgment(namespace: str, cache_key: str, result: dict, created_at: datetime | None = None, expires_at: datetime | None = None) -> bool:
    """Store a judgment. The first one stored for a key stays. Returns True when a new row was added."""
    values = {"namespace": namespace, "cache_key": cache_key, "result": result, "expires_at": expires_at}
    if created_at is not None:
        values["created_at"] = created_at
    with session_scope() as session:
        outcome = session.execute(
            insert(Judgment).values(**values).on_conflict_do_nothing(constraint="uq_judgments_namespace_cache_key")
            .returning(Judgment.id)
        )
        return outcome.first() is not None
