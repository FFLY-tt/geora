"""Create all tables

Revision ID: 0001
Revises: 
Create Date: 2026-11-28 15:54:23.024168
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('company_categories',
    sa.Column('domain', sa.Text(), nullable=False),
    sa.Column('category_id', sa.Text(), nullable=False),
    sa.Column('company_name', sa.Text(), server_default='', nullable=False),
    sa.Column('assignment', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('domain', name=op.f('pk_company_categories'))
    )
    op.create_index('ix_company_categories_category_id', 'company_categories', ['category_id'], unique=False)
    op.create_table('diagnosis_results',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('diagnosis_id', sa.Text(), nullable=False),
    sa.Column('domain', sa.Text(), nullable=False),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('expires_at > created_at', name=op.f('ck_diagnosis_results_expires_after_created')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_diagnosis_results')),
    sa.UniqueConstraint('diagnosis_id', name=op.f('uq_diagnosis_results_diagnosis_id'))
    )
    op.create_index('ix_diagnosis_results_domain_created_at', 'diagnosis_results', ['domain', sa.text('created_at DESC'), sa.text('id DESC')], unique=False)
    op.create_table('judgments',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('namespace', sa.Text(), nullable=False),
    sa.Column('cache_key', sa.Text(), nullable=False),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_judgments')),
    sa.UniqueConstraint('namespace', 'cache_key', name='uq_judgments_namespace_cache_key')
    )
    op.create_table('leads',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('email', sa.Text(), nullable=False),
    sa.Column('email_key', sa.Text(), sa.Computed('lower(email)', persisted=True), nullable=False),
    sa.Column('company_name', sa.Text(), nullable=False),
    sa.Column('domain', sa.Text(), nullable=False),
    sa.Column('dimensions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('captured_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("char_length(email) BETWEEN 3 AND 320 AND position('@' in email) > 1", name=op.f('ck_leads_email_shape')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_leads')),
    sa.UniqueConstraint('email_key', 'domain', name='uq_leads_email_key_domain')
    )
    op.create_table('workspaces',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('domain', sa.Text(), nullable=True),
    sa.Column('monthly_cost_cap_usd', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('settings', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('monthly_cost_cap_usd IS NULL OR monthly_cost_cap_usd >= 0', name=op.f('ck_workspaces_cap_not_negative')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workspaces')),
    sa.UniqueConstraint('domain', name=op.f('uq_workspaces_domain'))
    )
    op.create_table('api_call_log',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('diagnosis_id', sa.Text(), nullable=True),
    sa.Column('workspace_id', sa.BigInteger(), nullable=True),
    sa.Column('provider', sa.Text(), nullable=False),
    sa.Column('model', sa.Text(), nullable=True),
    sa.Column('purpose', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('duration_ms', sa.Integer(), nullable=True),
    sa.Column('tokens_in', sa.Integer(), nullable=True),
    sa.Column('tokens_out', sa.Integer(), nullable=True),
    sa.Column('response_bytes', sa.BigInteger(), nullable=True),
    sa.Column('cost_usd', sa.Numeric(precision=12, scale=6), server_default=sa.text('0'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('cost_usd >= 0', name=op.f('ck_api_call_log_cost_not_negative')),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name=op.f('fk_api_call_log_workspace_id_workspaces'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_api_call_log'))
    )
    op.create_index('ix_api_call_log_created_at', 'api_call_log', ['created_at'], unique=False)
    op.create_index('ix_api_call_log_diagnosis_id', 'api_call_log', ['diagnosis_id'], unique=False)
    op.create_index('ix_api_call_log_workspace_id_created_at', 'api_call_log', ['workspace_id', 'created_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_api_call_log_workspace_id_created_at', table_name='api_call_log')
    op.drop_index('ix_api_call_log_diagnosis_id', table_name='api_call_log')
    op.drop_index('ix_api_call_log_created_at', table_name='api_call_log')
    op.drop_table('api_call_log')
    op.drop_table('workspaces')
    op.drop_table('leads')
    op.drop_table('judgments')
    op.drop_index('ix_diagnosis_results_domain_created_at', table_name='diagnosis_results')
    op.drop_table('diagnosis_results')
    op.drop_index('ix_company_categories_category_id', table_name='company_categories')
    op.drop_table('company_categories')
