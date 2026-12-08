"""tasks can be verified

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-08 09:00:00.000000
"""
from alembic import op


revision = '0028'
down_revision = '0027'
branch_labels = None
depends_on = None

_OLD = "status IN ('proposed', 'drafted', 'awaiting_approval', 'approved', 'executed', 'measured', 'rejected', 'failed')"
_NEW = "status IN ('proposed', 'drafted', 'awaiting_approval', 'approved', 'executed', 'verified', 'measured', 'rejected', 'failed')"


def upgrade() -> None:
    op.drop_constraint(op.f('ck_tasks_status_known'), 'tasks', type_='check')
    op.create_check_constraint(op.f('ck_tasks_status_known'), 'tasks', _NEW)


def downgrade() -> None:
    # A task that is verified is moved back to executed first, so the old constraint holds.
    op.execute("UPDATE tasks SET status = 'executed' WHERE status = 'verified'")
    op.drop_constraint(op.f('ck_tasks_status_known'), 'tasks', type_='check')
    op.create_check_constraint(op.f('ck_tasks_status_known'), 'tasks', _OLD)
