"""Emails left by visitors."""

from datetime import datetime

from sqlalchemy.dialects.postgresql import insert

from shared.db.models import Lead
from shared.db.session import session_scope


def add_lead(email: str, company_name: str, domain: str, dimensions: list, captured_at: datetime | None = None) -> bool:
    """
    Store one lead. The same email (any letter case) for the same domain is stored once, so a double
    click or a retry adds nothing. Returns True when a new row was added.
    """
    values = {"email": email, "company_name": company_name, "domain": domain, "dimensions": dimensions}
    if captured_at is not None:
        values["captured_at"] = captured_at
    with session_scope() as session:
        result = session.execute(
            insert(Lead).values(**values).on_conflict_do_nothing(constraint="uq_leads_email_key_domain")
            .returning(Lead.id)
        )
        return result.first() is not None
