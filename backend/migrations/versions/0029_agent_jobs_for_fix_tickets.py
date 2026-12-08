"""agent jobs for fix tickets

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-08 09:30:00.000000
"""
from alembic import op


revision = '0029'
down_revision = '0028'
branch_labels = None
depends_on = None

_OLD = "kind IN ('plan', 'write_draft', 'publish_wordpress', 'recheck_draft')"
_NEW = "kind IN ('plan', 'write_draft', 'publish_wordpress', 'recheck_draft', 'make_fix_tickets', 'verify_ticket')"


def upgrade() -> None:
    op.drop_constraint('ck_agent_jobs_kind_known', 'agent_jobs', type_='check')
    op.create_check_constraint('ck_agent_jobs_kind_known', 'agent_jobs', _NEW)


def downgrade() -> None:
    # The jobs of the new kinds are removed first, so the old constraint holds.
    op.execute("DELETE FROM agent_jobs WHERE kind IN ('make_fix_tickets', 'verify_ticket')")
    op.drop_constraint('ck_agent_jobs_kind_known', 'agent_jobs', type_='check')
    op.create_check_constraint('ck_agent_jobs_kind_known', 'agent_jobs', _OLD)
