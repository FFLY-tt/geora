"""create agent_results

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-28 19:21:43.141102
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('agent_results',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('cache_name', sa.Text(), nullable=False),
    sa.Column('domain', sa.Text(), nullable=False),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('expires_at > created_at', name=op.f('ck_agent_results_expires_after_created')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_agent_results'))
    )
    op.create_index('ix_agent_results_cache_name_domain_created_at', 'agent_results', ['cache_name', 'domain', sa.text('created_at DESC'), sa.text('id DESC')], unique=False)


def downgrade() -> None:
    op.drop_index('ix_agent_results_cache_name_domain_created_at', table_name='agent_results')
    op.drop_table('agent_results')
