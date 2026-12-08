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


def free_spend_today(now: datetime | None = None, source: str = "free") -> Decimal:
    """What the diagnoses of `source` spent today (UTC), from the call records: the calls that belong to a diagnosis job. Unknown costs count as zero."""
    start = datetime.combine(_today(now), datetime.min.time(), tzinfo=timezone.utc)
    with session_scope() as session:
        total = session.scalar(
            select(func.coalesce(func.sum(ApiCallLog.cost_usd), 0))
            .join(DiagnosisJob, DiagnosisJob.id == ApiCallLog.diagnosis_id)
            .where(ApiCallLog.created_at >= start, ApiCallLog.created_at < start + timedelta(days=1), DiagnosisJob.source == source)
        )
        return Decimal(total)


DEFAULT_DIAGNOSIS_COST = Decimal("0.20")
AVERAGE_OF_LAST = 20


def average_diagnosis_cost() -> Decimal:
    """The average real cost of the last 20 finished diagnoses that have call records. 0.20 dollars when there is no data."""
    with session_scope() as session:
        rows = session.execute(
            select(func.sum(ApiCallLog.cost_usd))
            .join(DiagnosisJob, DiagnosisJob.id == ApiCallLog.diagnosis_id)
            .where(DiagnosisJob.status == "done")
            .group_by(DiagnosisJob.id, DiagnosisJob.created_at)
            .order_by(DiagnosisJob.created_at.desc())
            .limit(AVERAGE_OF_LAST)
        ).scalars().all()
    costs = [Decimal(c) for c in rows if c is not None]
    return sum(costs, Decimal(0)) / len(costs) if costs else DEFAULT_DIAGNOSIS_COST


def in_flight_estimate(source: str = "free") -> Decimal:
    """
    What the diagnoses that are queued or running will still cost: for each one the average cost (average_diagnosis_cost) minus what
    its calls cost already, never below zero. Added to the spend of today, so a burst of requests cannot all pass before the first
    diagnosis has recorded a call. Only the jobs of `source` are counted, so the reports the team orders never use up the free budget.
    """
    estimate = average_diagnosis_cost()
    with session_scope() as session:
        rows = session.execute(
            select(DiagnosisJob.id, func.coalesce(func.sum(ApiCallLog.cost_usd), 0))
            .outerjoin(ApiCallLog, ApiCallLog.diagnosis_id == DiagnosisJob.id)
            .where(DiagnosisJob.status.in_(("queued", "running")), DiagnosisJob.source == source)
            .group_by(DiagnosisJob.id)
        ).all()
    return sum((max(estimate - Decimal(spent), Decimal(0)) for _, spent in rows), Decimal(0))
