"""Keep our own cost estimate next to the cost the provider reports

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('api_call_log', sa.Column('estimated_cost_usd', sa.Numeric(precision=12, scale=6), nullable=True))
    op.add_column('api_call_log', sa.Column('cost_source', sa.Text(), nullable=True))
    op.add_column('api_call_log', sa.Column('tokens_cache_hit', sa.Integer(), nullable=True))
    op.create_check_constraint('estimate_not_negative', 'api_call_log', 'estimated_cost_usd IS NULL OR estimated_cost_usd >= 0')
    op.create_check_constraint('cost_source_known', 'api_call_log', "cost_source IS NULL OR cost_source IN ('provider', 'price_table')")


def downgrade() -> None:
    op.drop_constraint(op.f('ck_api_call_log_cost_source_known'), 'api_call_log', type_='check')
    op.drop_constraint(op.f('ck_api_call_log_estimate_not_negative'), 'api_call_log', type_='check')
    op.drop_column('api_call_log', 'tokens_cache_hit')
    op.drop_column('api_call_log', 'cost_source')
    op.drop_column('api_call_log', 'estimated_cost_usd')
