"""competitor lists, the review log of question set drafts, and one draft per category

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-02 09:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'category_competitors',
        sa.Column('category_id', sa.Text(), nullable=False),
        sa.Column('candidates', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('selected', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('status', sa.Text(), server_default='candidates', nullable=False),
        sa.Column('method_version', sa.Text(), nullable=True),
        sa.Column('reviewed_by', sa.Text(), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('candidates', 'approved')", name='ck_category_competitors_status_known'),
        sa.PrimaryKeyConstraint('category_id', name='pk_category_competitors'),
    )
    op.create_table(
        'question_set_reviews',
        sa.Column('id', sa.BigInteger(), nullable=False),
        sa.Column('category_id', sa.Text(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('actor', sa.Text(), nullable=False),
        sa.Column('action', sa.Text(), nullable=False),
        sa.Column('detail', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_question_set_reviews'),
    )
    op.create_index('ix_question_set_reviews_category_id', 'question_set_reviews', ['category_id', 'id'])
    op.create_index('uq_question_sets_one_draft', 'question_sets', ['category_id'], unique=True, postgresql_where=sa.text("status = 'draft'"))


def downgrade() -> None:
    op.drop_index('uq_question_sets_one_draft', table_name='question_sets', postgresql_where=sa.text("status = 'draft'"))
    op.drop_index('ix_question_set_reviews_category_id', table_name='question_set_reviews')
    op.drop_table('question_set_reviews')
    op.drop_table('category_competitors')
