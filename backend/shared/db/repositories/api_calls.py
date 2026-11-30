"""The record of every call to an outside model service, and the money spent per workspace per month."""

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select

from shared.db.models import ApiCallLog, Workspace
from shared.db.session import session_scope


def add_call(
    *, provider: str, status: str, model: str | None = None, purpose: str | None = None, diagnosis_id: str | None = None,
    workspace_id: int | None = None, duration_ms: int | None = None, tokens_in: int | None = None,
    tokens_out: int | None = None, response_bytes: int | None = None, cost_usd: Decimal | None = None,
    estimated_cost_usd: Decimal | None = None, cost_source: str | None = None, tokens_cache_hit: int | None = None,
    search_queries: int | None = None,
) -> None:
    """Write one row. cost_usd is empty when the price is not known."""
    with session_scope() as session:
        session.add(ApiCallLog(
            provider=provider, status=status, model=model, purpose=purpose, diagnosis_id=diagnosis_id,
            workspace_id=workspace_id, duration_ms=duration_ms, tokens_in=tokens_in, tokens_out=tokens_out,
            response_bytes=response_bytes, cost_usd=cost_usd, estimated_cost_usd=estimated_cost_usd,
            cost_source=cost_source, tokens_cache_hit=tokens_cache_hit, search_queries=search_queries,
        ))


def month_start(now: datetime) -> datetime:
    now = now.astimezone(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def cap_status(workspace_id: int, now: datetime | None = None) -> tuple[Decimal | None, Decimal]:
    """(monthly cap or None when the workspace has none, money spent so far this UTC month). Calls with an unknown cost count as zero."""
    moment = now or datetime.now(timezone.utc)
    with session_scope() as session:
        cap = session.scalars(select(Workspace.monthly_cost_cap_usd).where(Workspace.id == workspace_id)).first()
        spent = session.scalar(
            select(func.coalesce(func.sum(ApiCallLog.cost_usd), 0)).where(
                ApiCallLog.workspace_id == workspace_id, ApiCallLog.created_at >= month_start(moment)
            )
        )
        return cap, Decimal(spent)


def search_queries_this_month(provider: str, now: datetime | None = None) -> int:
    """The web searches `provider` has made so far this UTC month, over every model. The free allowance counts these."""
    moment = now or datetime.now(timezone.utc)
    with session_scope() as session:
        return int(session.scalar(
            select(func.coalesce(func.sum(ApiCallLog.search_queries), 0)).where(
                ApiCallLog.provider == provider, ApiCallLog.created_at >= month_start(moment)
            )
        ))


def run_cost(run_id: str, purpose: str | None = None) -> tuple[Decimal, int]:
    """(money spent, number of calls) of one run: a diagnosis id or a task id, optionally for one purpose. Unknown costs count as zero."""
    with session_scope() as session:
        query = select(func.coalesce(func.sum(ApiCallLog.cost_usd), 0), func.count()).where(ApiCallLog.diagnosis_id == run_id)
        if purpose:
            query = query.where(ApiCallLog.purpose == purpose)
        spent, calls = session.execute(query).one()
        return Decimal(spent), int(calls)
