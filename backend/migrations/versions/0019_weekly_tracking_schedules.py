"""weekly tracking schedules

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-03 17:32:11.571512
"""
from alembic import op
import sqlalchemy as sa


revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('tracking_schedules',
    sa.Column('workspace_id', sa.BigInteger(), nullable=False),
    sa.Column('state', sa.Text(), server_default='active', nullable=False),
    sa.Column('weekday', sa.Integer(), server_default='0', nullable=False),
    sa.Column('hour', sa.Integer(), server_default='9', nullable=False),
    sa.Column('timezone', sa.Text(), server_default='America/Toronto', nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('paused_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('parallel_set_id', sa.BigInteger(), nullable=True),
    sa.Column('parallel_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("state IN ('active', 'paused')", name=op.f('ck_tracking_schedules_state_known')),
    sa.CheckConstraint('hour BETWEEN 0 AND 23', name=op.f('ck_tracking_schedules_hour_range')),
    sa.CheckConstraint('weekday BETWEEN 0 AND 6', name=op.f('ck_tracking_schedules_weekday_range')),
    sa.ForeignKeyConstraint(['parallel_set_id'], ['tracking_sets.id'], name=op.f('fk_tracking_schedules_parallel_set_id_tracking_sets'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_tracking_schedules_workspace_id_workspaces'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('workspace_id', name=op.f('pk_tracking_schedules'))
    )
    op.add_column('tracking_rounds', sa.Column('period_key', sa.Text(), nullable=True))
    op.create_index('uq_tracking_rounds_set_period', 'tracking_rounds', ['set_id', 'period_key'], unique=True, postgresql_where=sa.text('period_key IS NOT NULL'))
    op.create_index('uq_tracking_sets_one_previous', 'tracking_sets', ['workspace_id'], unique=True, postgresql_where=sa.text("status = 'previous'"))
    # The check constraints are not compared by autogenerate, so the two new states are added by hand.
    op.drop_constraint(op.f('ck_tracking_sets_status_known'), 'tracking_sets', type_='check')
    op.create_check_constraint(op.f('ck_tracking_sets_status_known'), 'tracking_sets', "status IN ('draft', 'active', 'previous', 'retired')")
    op.drop_constraint(op.f('ck_tracking_rounds_status_known'), 'tracking_rounds', type_='check')
    op.create_check_constraint(op.f('ck_tracking_rounds_status_known'), 'tracking_rounds', "status IN ('queued', 'running', 'done', 'failed', 'skipped')")


def downgrade() -> None:
    op.execute("DELETE FROM tracking_rounds WHERE status = 'skipped'")
    op.execute("UPDATE tracking_sets SET status = 'retired' WHERE status = 'previous'")
    op.drop_constraint(op.f('ck_tracking_rounds_status_known'), 'tracking_rounds', type_='check')
    op.create_check_constraint(op.f('ck_tracking_rounds_status_known'), 'tracking_rounds', "status IN ('queued', 'running', 'done', 'failed')")
    op.drop_constraint(op.f('ck_tracking_sets_status_known'), 'tracking_sets', type_='check')
    op.create_check_constraint(op.f('ck_tracking_sets_status_known'), 'tracking_sets', "status IN ('draft', 'active', 'retired')")
    op.drop_index('uq_tracking_sets_one_previous', table_name='tracking_sets', postgresql_where=sa.text("status = 'previous'"))
    op.drop_index('uq_tracking_rounds_set_period', table_name='tracking_rounds', postgresql_where=sa.text('period_key IS NOT NULL'))
    op.drop_column('tracking_rounds', 'period_key')
    op.drop_table('tracking_schedules')
