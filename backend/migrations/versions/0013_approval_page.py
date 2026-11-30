"""draft versions, the reason of a rejection and the agent job queue

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-30 18:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('approvals', sa.Column('reason', sa.Text(), nullable=True))
    op.create_check_constraint('ck_approvals_rejection_has_reason', 'approvals', "decision <> 'rejected' OR btrim(coalesce(reason, '')) <> ''")
    op.create_table(
        'task_versions',
        sa.Column('task_id', sa.Text(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('draft', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_by', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('version >= 1', name='ck_task_versions_version_positive'),
        sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name='fk_task_versions_task_id_tasks', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('task_id', 'version', name='pk_task_versions'),
    )
    op.create_table(
        'agent_jobs',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('workspace_id', sa.BigInteger(), nullable=False),
        sa.Column('job_key', sa.Text(), nullable=False),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('status', sa.Text(), server_default='queued', nullable=False),
        sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
        sa.Column('locked_by', sa.Text(), nullable=True),
        sa.Column('heartbeat_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('run_after', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('error_reason', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name='ck_agent_jobs_status_known'),
        sa.CheckConstraint("kind IN ('plan', 'write_draft')", name='ck_agent_jobs_kind_known'),
        sa.CheckConstraint('attempts >= 0', name='ck_agent_jobs_attempts_not_negative'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name='fk_agent_jobs_workspace_id_workspaces', ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name='pk_agent_jobs'),
    )
    op.create_index('uq_agent_jobs_one_active_per_key', 'agent_jobs', ['job_key'], unique=True, postgresql_where=sa.text("status IN ('queued', 'running')"))
    op.create_index('ix_agent_jobs_status_run_after', 'agent_jobs', ['status', 'run_after'])


def downgrade() -> None:
    op.drop_index('ix_agent_jobs_status_run_after', table_name='agent_jobs')
    op.drop_index('uq_agent_jobs_one_active_per_key', table_name='agent_jobs', postgresql_where=sa.text("status IN ('queued', 'running')"))
    op.drop_table('agent_jobs')
    op.drop_table('task_versions')
    op.drop_constraint('ck_approvals_rejection_has_reason', 'approvals', type_='check')
    op.drop_column('approvals', 'reason')
