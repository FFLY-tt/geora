"""Finished diagnosis results. Rows are only added; the newest row of a domain is the current one."""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from shared.db.models import DiagnosisResult
from shared.db.session import session_scope


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_entry(row: DiagnosisResult) -> dict:
    """The stored result with `cached_at` added, the shape the API has always used, and `fresh_until`: from that moment a new check runs."""
    return {**row.result, "cached_at": row.created_at.isoformat(), "fresh_until": row.expires_at.isoformat()}


def add_result(domain: str, result: dict, ttl: timedelta, diagnosis_id: str | None = None, created_at: datetime | None = None) -> dict:
    """
    Store `result` for `domain`, fresh for `ttl`, and return the stored entry. Saving the same
    `diagnosis_id` twice keeps the first row and returns it, so a retry adds nothing.
    """
    created = created_at or _utcnow()
    run_id = diagnosis_id or str(uuid.uuid4())
    with session_scope() as session:
        session.execute(
            insert(DiagnosisResult)
            .values(diagnosis_id=run_id, domain=domain, result=result, created_at=created, expires_at=created + ttl)
            .on_conflict_do_nothing(index_elements=["diagnosis_id"])
        )
        row = session.scalars(select(DiagnosisResult).where(DiagnosisResult.diagnosis_id == run_id)).one()
        return _as_entry(row)


def has_diagnosis(diagnosis_id: str) -> bool:
    """True when a result for this diagnosis id is stored."""
    with session_scope() as session:
        return session.scalars(select(DiagnosisResult.id).where(DiagnosisResult.diagnosis_id == diagnosis_id)).first() is not None


def entry_by_diagnosis_id(diagnosis_id: str) -> dict | None:
    """The stored entry of one diagnosis run, expired or not, or None."""
    with session_scope() as session:
        row = session.scalars(select(DiagnosisResult).where(DiagnosisResult.diagnosis_id == diagnosis_id)).first()
        return _as_entry(row) if row else None


def recent(limit: int = 20) -> list[dict]:
    """The newest saved diagnoses of all domains: {diagnosis_id, domain, company_name, created_at}. Without the results themselves."""
    with session_scope() as session:
        rows = session.scalars(select(DiagnosisResult).order_by(DiagnosisResult.created_at.desc(), DiagnosisResult.id.desc()).limit(limit)).all()
        return [
            {"diagnosis_id": r.diagnosis_id, "domain": r.domain, "company_name": (r.result or {}).get("company_name") or r.domain, "created_at": r.created_at.isoformat()}
            for r in rows
        ]


def newest_entry(domain: str, engine: str | None = None) -> dict | None:
    """The newest stored entry for `domain`, expired or not. With `engine`, only entries made by that answer engine."""
    with session_scope() as session:
        row = session.scalars(_newest(domain, engine)).first()
        return _as_entry(row) if row else None


def newest_fresh_entry(domain: str, now: datetime | None = None, engine: str | None = None, method: str | None = None) -> dict | None:
    """The newest entry for `domain` if it has not expired yet, else None. Expiry is judged here, at read time."""
    with session_scope() as session:
        row = session.scalars(_newest(domain, engine, method)).first()
        if row is None or row.expires_at <= (now or _utcnow()):
            return None
        return _as_entry(row)


def newest_fresh_with_id(domain: str, now: datetime | None = None, engine: str | None = None, method: str | None = None) -> tuple[str, dict] | None:
    """Like newest_fresh_entry, with the diagnosis id of the row: (diagnosis_id, entry), or None."""
    with session_scope() as session:
        row = session.scalars(_newest(domain, engine, method)).first()
        if row is None or row.expires_at <= (now or _utcnow()):
            return None
        return row.diagnosis_id, _as_entry(row)


def replace_competitors(domain: str, competitors: list[dict] | None, comparison: dict | None) -> dict | None:
    """
    Change the competitor list and comparison inside the newest entry of `domain` and leave every
    other field, including the time, as it was. The row is locked while it changes, so two requests
    do not overwrite each other half way. Returns the new entry, or None when there is none.
    """
    with session_scope() as session:
        row = session.scalars(_newest(domain).with_for_update()).first()
        if row is None:
            return None
        # A new dict, so the change is noticed and saved.
        row.result = {**row.result, "competitors": competitors or None, "competitor_comparison": comparison}
        session.flush()
        return _as_entry(row)


def _newest(domain: str, engine: str | None = None, method: str | None = None):
    """
    The newest row of `domain`. A row stored before the engine was recorded was made by perplexity, and one stored before
    the method version was recorded has version v1. With `method`, only rows of that version of asking the engine.
    """
    query = select(DiagnosisResult).where(DiagnosisResult.domain == domain)
    if engine is not None:
        query = query.where(func.coalesce(DiagnosisResult.result["answer_engine"].astext, "perplexity") == engine)
    if method is not None:
        query = query.where(func.coalesce(DiagnosisResult.result["answer_engine_method"].astext, "v1") == method)
    return (
        query
        .order_by(DiagnosisResult.created_at.desc(), DiagnosisResult.id.desc())
        .limit(1)
    )
