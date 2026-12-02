"""a diagnosis can wait for the review of a new category, and remember where to send the result

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-02 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None

ACTIVE = "status IN ('queued', 'running', 'waiting_review')"
OLD_ACTIVE = "status IN ('queued', 'running')"


def upgrade() -> None:
    op.add_column('diagnosis_jobs', sa.Column('category_id', sa.Text(), nullable=True))
    op.add_column('diagnosis_jobs', sa.Column('notify_email', sa.Text(), nullable=True))
    op.add_column('diagnosis_jobs', sa.Column('notified_at', sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(op.f('ck_diagnosis_jobs_status_known'), 'diagnosis_jobs', type_='check')
    op.create_check_constraint(op.f('ck_diagnosis_jobs_status_known'), 'diagnosis_jobs', "status IN ('queued', 'running', 'waiting_review', 'done', 'failed')")
    op.drop_index('uq_diagnosis_jobs_one_active_per_key', table_name='diagnosis_jobs')
    op.create_index('uq_diagnosis_jobs_one_active_per_key', 'diagnosis_jobs', ['job_key'], unique=True, postgresql_where=sa.text(ACTIVE))
    op.create_index('ix_diagnosis_jobs_waiting_category', 'diagnosis_jobs', ['category_id'], postgresql_where=sa.text("status = 'waiting_review'"))


def downgrade() -> None:
    op.drop_index('ix_diagnosis_jobs_waiting_category', table_name='diagnosis_jobs')
    op.execute("UPDATE diagnosis_jobs SET status = 'failed', error_reason = 'Stopped' WHERE status = 'waiting_review'")
    op.drop_index('uq_diagnosis_jobs_one_active_per_key', table_name='diagnosis_jobs')
    op.create_index('uq_diagnosis_jobs_one_active_per_key', 'diagnosis_jobs', ['job_key'], unique=True, postgresql_where=sa.text(OLD_ACTIVE))
    op.drop_constraint(op.f('ck_diagnosis_jobs_status_known'), 'diagnosis_jobs', type_='check')
    op.create_check_constraint(op.f('ck_diagnosis_jobs_status_known'), 'diagnosis_jobs', "status IN ('queued', 'running', 'done', 'failed')")
    op.drop_column('diagnosis_jobs', 'notified_at')
    op.drop_column('diagnosis_jobs', 'notify_email')
    op.drop_column('diagnosis_jobs', 'category_id')
