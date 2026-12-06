"""category terms

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-06 16:10:00.000000
"""
import json

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0022'
down_revision = '0021'
branch_labels = None
depends_on = None

# The words of the categories that exist today. A person can change them with scripts/question_sets.py terms.
TERMS = {
    "sales-crm-software": ["CRM", "customer relationship management", "leads", "sales pipeline"],
    "sales-video-engagement-platform": ["video", "videos", "cold outreach"],
    "small-business-accounting-software": ["accounting", "bookkeeping", "invoices", "expenses", "the books", "tax season"],
    "web-script-and-tracker-compliance-monitoring": ["script", "scripts", "tracker", "trackers", "cookie", "cookies", "client-side", "privacy compliance"],
    "product-management-software": ["product management", "roadmap", "product roadmap", "customer feedback", "feature requests"],
}


def upgrade() -> None:
    op.add_column('category_competitors', sa.Column('category_terms', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False))
    connection = op.get_bind()
    for category_id, terms in TERMS.items():
        updated = connection.execute(
            sa.text("UPDATE category_competitors SET category_terms = CAST(:terms AS jsonb) WHERE category_id = :id"),
            {"terms": json.dumps(terms), "id": category_id},
        )
        if not updated.rowcount and connection.execute(sa.text("SELECT 1 FROM question_sets WHERE category_id = :id LIMIT 1"), {"id": category_id}).first():
            connection.execute(
                sa.text("INSERT INTO category_competitors (category_id, category_terms) VALUES (:id, CAST(:terms AS jsonb))"),
                {"terms": json.dumps(terms), "id": category_id},
            )


def downgrade() -> None:
    op.drop_column('category_competitors', 'category_terms')
