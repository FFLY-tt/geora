"""an ended fix ticket no longer holds its source key

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-09 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0031'
down_revision = '0030'
branch_labels = None
depends_on = None

_NAME = 'uq_tasks_workspace_source_key'
_NEW = "source_key IS NOT NULL AND NOT (kind = 'ai-readability-fix' AND status IN ('verified', 'measured', 'rejected', 'failed'))"


def upgrade() -> None:
    op.drop_index(_NAME, table_name='tasks')
    op.create_index(_NAME, 'tasks', ['workspace_id', 'source_key'], unique=True, postgresql_where=sa.text(_NEW))


def downgrade() -> None:
    # The old index allows one row for each key. The older rows keep their data and lose only the key.
    op.execute(
        "UPDATE tasks SET source_key = NULL WHERE source_key IS NOT NULL AND id NOT IN ("
        "SELECT DISTINCT ON (workspace_id, source_key) id FROM tasks WHERE source_key IS NOT NULL "
        "ORDER BY workspace_id, source_key, created_at DESC, id DESC)"
    )
    op.drop_index(_NAME, table_name='tasks')
    op.create_index(_NAME, 'tasks', ['workspace_id', 'source_key'], unique=True, postgresql_where=sa.text('source_key IS NOT NULL'))
