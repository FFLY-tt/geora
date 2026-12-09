"""agent jobs apply ticket

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-09 09:00:00.000000
"""
from alembic import op


revision = '0030'
down_revision = '0029'
branch_labels = None
depends_on = None

_OLD = "kind IN ('plan', 'write_draft', 'publish_wordpress', 'recheck_draft', 'make_fix_tickets', 'verify_ticket')"
_NEW = "kind IN ('plan', 'write_draft', 'publish_wordpress', 'recheck_draft', 'make_fix_tickets', 'verify_ticket', 'apply_ticket')"


def upgrade() -> None:
    op.drop_constraint('ck_agent_jobs_kind_known', 'agent_jobs', type_='check')
    op.create_check_constraint('ck_agent_jobs_kind_known', 'agent_jobs', _NEW)


def downgrade() -> None:
    op.execute("DELETE FROM agent_jobs WHERE kind = 'apply_ticket'")
    op.drop_constraint('ck_agent_jobs_kind_known', 'agent_jobs', type_='check')
    op.create_check_constraint('ck_agent_jobs_kind_known', 'agent_jobs', _OLD)
