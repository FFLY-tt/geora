"""create diagnosis_jobs and diagnosis_job_steps

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-29 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('diagnosis_jobs',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('job_key', sa.Text(), nullable=False),
    sa.Column('company_name', sa.Text(), nullable=False),
    sa.Column('domain', sa.Text(), nullable=False),
    sa.Column('competitors', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('status', sa.Text(), server_default='queued', nullable=False),
    sa.Column('step', sa.Text(), nullable=True),
    sa.Column('progress_text', sa.Text(), server_default='', nullable=False),
    sa.Column('progress_percent', sa.Integer(), server_default='0', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('locked_by', sa.Text(), nullable=True),
    sa.Column('heartbeat_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('run_after', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('error_reason', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name=op.f('ck_diagnosis_jobs_status_known')),
    sa.CheckConstraint('progress_percent BETWEEN 0 AND 100', name=op.f('ck_diagnosis_jobs_percent_in_range')),
    sa.CheckConstraint('attempts >= 0', name=op.f('ck_diagnosis_jobs_attempts_not_negative')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_diagnosis_jobs'))
    )
    op.create_index('uq_diagnosis_jobs_one_active_per_key', 'diagnosis_jobs', ['job_key'], unique=True, postgresql_where=sa.text("status IN ('queued', 'running')"))
    op.create_index('ix_diagnosis_jobs_status_run_after', 'diagnosis_jobs', ['status', 'run_after'], unique=False)
    op.create_table('diagnosis_job_steps',
    sa.Column('job_id', sa.Text(), nullable=False),
    sa.Column('step', sa.Text(), nullable=False),
    sa.Column('output', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['job_id'], ['diagnosis_jobs.id'], name=op.f('fk_diagnosis_job_steps_job_id_diagnosis_jobs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('job_id', 'step', name=op.f('pk_diagnosis_job_steps'))
    )


def downgrade() -> None:
    op.drop_table('diagnosis_job_steps')
    op.drop_index('ix_diagnosis_jobs_status_run_after', table_name='diagnosis_jobs')
    op.drop_index('uq_diagnosis_jobs_one_active_per_key', table_name='diagnosis_jobs')
    op.drop_table('diagnosis_jobs')
