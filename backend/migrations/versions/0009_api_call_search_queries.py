"""add search_queries to api_call_log

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-30 09:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('api_call_log', sa.Column('search_queries', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('api_call_log', 'search_queries')
