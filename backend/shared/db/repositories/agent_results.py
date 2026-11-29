"""Stored answers of the agent routes. Rows are only added; the newest fresh row of a name and domain is served."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from shared.db.models import AgentResult
from shared.db.session import session_scope


def _entry(row: AgentResult) -> dict:
    return {**row.result, "cached_at": row.created_at.isoformat()}


def newest_fresh(cache_name: str, domain: str, now: datetime | None = None) -> dict | None:
    """The newest stored answer for `domain` under `cache_name` if it has not expired (checked here, at read time), else None."""
    with session_scope() as session:
        row = session.scalars(
            select(AgentResult)
            .where(AgentResult.cache_name == cache_name, AgentResult.domain == domain)
            .order_by(AgentResult.created_at.desc(), AgentResult.id.desc())
            .limit(1)
        ).first()
        if row is None or row.expires_at <= (now or datetime.now(timezone.utc)):
            return None
        return _entry(row)


def add(cache_name: str, domain: str, result: dict, ttl: timedelta, created_at: datetime | None = None) -> dict:
    """Store an answer and return it with `cached_at`. Two requests saving at the same time add two rows; the newest is served."""
    created = created_at or datetime.now(timezone.utc)
    with session_scope() as session:
        row = AgentResult(cache_name=cache_name, domain=domain, result=result, created_at=created, expires_at=created + ttl)
        session.add(row)
        session.flush()
        return _entry(row)
