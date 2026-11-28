"""Let the cost of a call be empty when the price is not known

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column('api_call_log', 'cost_usd', existing_type=sa.Numeric(precision=12, scale=6), nullable=True, server_default=None)
    op.drop_constraint(op.f('ck_api_call_log_cost_not_negative'), 'api_call_log', type_='check')
    op.create_check_constraint('cost_not_negative', 'api_call_log', 'cost_usd IS NULL OR cost_usd >= 0')


def downgrade() -> None:
    op.execute("UPDATE api_call_log SET cost_usd = 0 WHERE cost_usd IS NULL")
    op.drop_constraint(op.f('ck_api_call_log_cost_not_negative'), 'api_call_log', type_='check')
    op.create_check_constraint('cost_not_negative', 'api_call_log', 'cost_usd >= 0')
    op.alter_column('api_call_log', 'cost_usd', existing_type=sa.Numeric(precision=12, scale=6), nullable=False, server_default=sa.text('0'))
