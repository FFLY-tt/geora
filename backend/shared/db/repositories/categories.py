"""Which category each company belongs to."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from shared.db.models import CompanyCategory
from shared.db.session import session_scope


def get_assignment(domain: str) -> dict | None:
    """The stored assignment for a normalized domain, or None."""
    with session_scope() as session:
        row = session.get(CompanyCategory, domain)
        return row.assignment if row else None


def list_assignments_in_category(category_id: str) -> list[dict]:
    """[{domain, company_name}] for the companies in `category_id`, sorted by domain."""
    with session_scope() as session:
        rows = session.execute(
            select(CompanyCategory.domain, CompanyCategory.company_name)
            .where(CompanyCategory.category_id == category_id)
            .order_by(CompanyCategory.domain)
        ).all()
        return [{"domain": domain, "company_name": name} for domain, name in rows]


def add_assignment(domain: str, assignment: dict) -> bool:
    """Store an assignment. An existing one is never changed. Returns True when a new row was added."""
    with session_scope() as session:
        outcome = session.execute(
            insert(CompanyCategory)
            .values(
                domain=domain,
                category_id=assignment.get("category_id", ""),
                company_name=assignment.get("company_name", ""),
                assignment=assignment,
            )
            .on_conflict_do_nothing(index_elements=["domain"])
            .returning(CompanyCategory.domain)
        )
        return outcome.first() is not None
