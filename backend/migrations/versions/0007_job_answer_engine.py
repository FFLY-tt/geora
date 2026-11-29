"""add answer_engine to diagnosis_jobs

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-29 20:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('diagnosis_jobs', sa.Column('answer_engine', sa.Text(), server_default='perplexity', nullable=False))


def downgrade() -> None:
    op.drop_column('diagnosis_jobs', 'answer_engine')
