"""add source_key to tasks so planning is safe to repeat

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-30 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('tasks', sa.Column('source_key', sa.Text(), nullable=True))
    op.create_index('uq_tasks_workspace_source_key', 'tasks', ['workspace_id', 'source_key'], unique=True, postgresql_where=sa.text('source_key IS NOT NULL'))


def downgrade() -> None:
    op.drop_index('uq_tasks_workspace_source_key', table_name='tasks', postgresql_where=sa.text('source_key IS NOT NULL'))
    op.drop_column('tasks', 'source_key')
