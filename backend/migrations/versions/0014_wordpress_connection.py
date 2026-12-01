"""the WordPress connection of a workspace and the publish job kind

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-01 09:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'wordpress_connections',
        sa.Column('workspace_id', sa.BigInteger(), nullable=False),
        sa.Column('site_url', sa.Text(), nullable=False),
        sa.Column('username', sa.Text(), nullable=False),
        sa.Column('password_encrypted', sa.Text(), nullable=False),
        sa.Column('publish_status', sa.Text(), server_default='draft', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("publish_status IN ('draft', 'publish')", name='ck_wordpress_connections_publish_status_known'),
        sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], name='fk_wordpress_connections_workspace_id_workspaces', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('workspace_id', name='pk_wordpress_connections'),
    )
    op.drop_constraint('ck_agent_jobs_kind_known', 'agent_jobs', type_='check')
    op.create_check_constraint('ck_agent_jobs_kind_known', 'agent_jobs', "kind IN ('plan', 'write_draft', 'publish_wordpress')")


def downgrade() -> None:
    op.execute("DELETE FROM agent_jobs WHERE kind = 'publish_wordpress'")
    op.drop_constraint('ck_agent_jobs_kind_known', 'agent_jobs', type_='check')
    op.create_check_constraint('ck_agent_jobs_kind_known', 'agent_jobs', "kind IN ('plan', 'write_draft')")
    op.drop_table('wordpress_connections')
