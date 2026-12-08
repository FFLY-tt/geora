"""
The reports the team prepares for companies that did not ask for them, and their share links (api/prospect_routes.py).

A link is a random token. It works until it expires or the team closes it. Every open of a working link is counted in one statement,
so two people opening it together are both counted. Nothing about the person who opens it is stored: no address, no browser.
"""

import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text, update

from shared.db.models import ProspectReport
from shared.db.session import session_scope

TOKEN_BYTES = 32


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _view(row: ProspectReport) -> dict:
    return {
        "id": row.id, "token": row.token, "company_name": row.company_name, "domain": row.domain, "category_id": row.category_id,
        "diagnosis_id": row.diagnosis_id, "created_by": row.created_by, "created_at": row.created_at, "expires_at": row.expires_at,
        "closed_at": row.closed_at, "open_count": row.open_count, "first_opened_at": row.first_opened_at, "last_opened_at": row.last_opened_at,
    }


def is_working(view: dict, now: datetime | None = None) -> bool:
    """A link works until it is closed or its day has passed."""
    return view["closed_at"] is None and view["expires_at"] > (now or _utcnow())


def create_or_get(
    company_name: str, domain: str, category_id: str, diagnosis_id: str, created_by: str, link_days: int, now: datetime | None = None,
) -> tuple[dict, bool]:
    """
    The report for `diagnosis_id` of `domain`, made once. Asking again while its link still works returns the same report and the same
    link (a double click, a second batch with the same site, a retry). A closed or expired link is never brought back: a new report with a
    new link is made. One lock per domain keeps two requests at the same moment from making two.
    """
    now = now or _utcnow()
    with session_scope() as session:
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:name))"), {"name": f"prospect:{domain}"})
        existing = session.scalars(
            select(ProspectReport)
            .where(ProspectReport.domain == domain, ProspectReport.diagnosis_id == diagnosis_id, ProspectReport.closed_at.is_(None), ProspectReport.expires_at > now)
            .order_by(ProspectReport.id.desc())
        ).first()
        if existing is not None:
            return _view(existing), False
        row = ProspectReport(
            token=secrets.token_urlsafe(TOKEN_BYTES), company_name=company_name, domain=domain, category_id=category_id,
            diagnosis_id=diagnosis_id, created_by=created_by, expires_at=now + timedelta(days=max(1, link_days)),
        )
        session.add(row)
        session.flush()
        return _view(row), True


def get_by_token(token: str) -> dict | None:
    """The report of a link, working or not, without counting an open. None for a token that was never made."""
    with session_scope() as session:
        row = session.scalars(select(ProspectReport).where(ProspectReport.token == token)).first()
        return _view(row) if row else None


def record_open(token: str, now: datetime | None = None) -> dict | None:
    """
    Count one open of a working link: the count goes up by one, the first time is set once, the last time is set every time. One statement,
    so nothing is lost when two opens arrive together. Returns the report, or None when the link does not work (then nothing is counted).
    """
    now = now or _utcnow()
    with session_scope() as session:
        row = session.scalars(
            update(ProspectReport)
            .where(ProspectReport.token == token, ProspectReport.closed_at.is_(None), ProspectReport.expires_at > now)
            .values(open_count=ProspectReport.open_count + 1, first_opened_at=func.coalesce(ProspectReport.first_opened_at, now), last_opened_at=now)
            .returning(ProspectReport)
        ).first()
        return _view(row) if row else None


def close(report_id: int, now: datetime | None = None) -> dict | None:
    """Close a link. Closing twice keeps the first time. Returns the report, or None for an unknown id."""
    now = now or _utcnow()
    with session_scope() as session:
        row = session.get(ProspectReport, report_id)
        if row is None:
            return None
        if row.closed_at is None:
            row.closed_at = now
        return _view(row)


def list_reports(limit: int = 200) -> list[dict]:
    """The newest reports first."""
    with session_scope() as session:
        rows = session.scalars(select(ProspectReport).order_by(ProspectReport.id.desc()).limit(limit)).all()
        return [_view(row) for row in rows]
