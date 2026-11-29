"""a task must belong to a workspace

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-30 09:05:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A task without a workspace has no spending cap. There is no real task yet, so they are removed, not guessed.
    op.execute("DELETE FROM tasks WHERE workspace_id IS NULL")
    op.drop_constraint('fk_tasks_workspace_id_workspaces', 'tasks', type_='foreignkey')
    op.alter_column('tasks', 'workspace_id', existing_type=sa.BigInteger(), nullable=False)
    op.create_foreign_key('fk_tasks_workspace_id_workspaces', 'tasks', 'workspaces', ['workspace_id'], ['id'], ondelete='RESTRICT')


def downgrade() -> None:
    op.drop_constraint('fk_tasks_workspace_id_workspaces', 'tasks', type_='foreignkey')
    op.alter_column('tasks', 'workspace_id', existing_type=sa.BigInteger(), nullable=True)
    op.create_foreign_key('fk_tasks_workspace_id_workspaces', 'tasks', 'workspaces', ['workspace_id'], ['id'], ondelete='SET NULL')
