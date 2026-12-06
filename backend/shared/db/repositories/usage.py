"""
The counters behind the limits (docs/02_decisions.md, D20 and D34): how many new free diagnoses one IP started today, how many emails
one IP left, how many calls a provider got today, and what the free diagnoses spent today. The day is the UTC day.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from shared.db.models import ApiCallLog, DiagnosisJob, UsageCounter
from shared.db.session import session_scope


def _today(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()


def consume(scope: str, key: str, limit: int, now: datetime | None = None) -> bool:
    """
    Take one place of `limit` for today. One atomic statement adds the row or raises it only while it is under the limit, so two
    requests at once cannot both take the last place. Returns False when the limit is used up (nothing is taken).
    """
    day = _today(now)
    with session_scope() as session:
        statement = insert(UsageCounter).values(scope=scope, key=key, day=day, count=1)
        statement = statement.on_conflict_do_update(
            index_elements=["scope", "key", "day"], set_={"count": UsageCounter.count + 1}, where=UsageCounter.count < limit,
        ).returning(UsageCounter.count)
        # A limit of 0 refuses everything, also the first place.
        if limit <= 0:
            return False
        return session.execute(statement).first() is not None


def release(scope: str, key: str, now: datetime | None = None) -> None:
    """Give back one place taken today (a request that turned out to need no new work). Never below zero."""
    with session_scope() as session:
        session.execute(
            update(UsageCounter).where(UsageCounter.scope == scope, UsageCounter.key == key, UsageCounter.day == _today(now), UsageCounter.count > 0)
            .values(count=UsageCounter.count - 1)
        )


def used(scope: str, key: str, now: datetime | None = None) -> int:
    with session_scope() as session:
        return session.scalar(select(UsageCounter.count).where(UsageCounter.scope == scope, UsageCounter.key == key, UsageCounter.day == _today(now))) or 0


def free_spend_today(now: datetime | None = None) -> Decimal:
    """What the free diagnoses spent today (UTC), from the call records: the calls that belong to a diagnosis job. Unknown costs count as zero."""
    start = datetime.combine(_today(now), datetime.min.time(), tzinfo=timezone.utc)
    with session_scope() as session:
        total = session.scalar(
            select(func.coalesce(func.sum(ApiCallLog.cost_usd), 0))
            .join(DiagnosisJob, DiagnosisJob.id == ApiCallLog.diagnosis_id)
            .where(ApiCallLog.created_at >= start, ApiCallLog.created_at < start + timedelta(days=1))
        )
        return Decimal(total)
