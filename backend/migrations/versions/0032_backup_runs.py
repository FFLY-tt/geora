"""backup runs, so the health check can see a backup that stopped

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-09 15:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0032'
down_revision = '0031'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'backup_runs',
        sa.Column('id', sa.BigInteger(), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ok', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('detail', sa.Text(), server_default='', nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_backup_runs')),
    )
    op.create_index('ix_backup_runs_ok_finished_at', 'backup_runs', ['ok', 'finished_at'])


def downgrade() -> None:
    op.drop_index('ix_backup_runs_ok_finished_at', table_name='backup_runs')
    op.drop_table('backup_runs')
