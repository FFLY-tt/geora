"""Create question_sets with the guard that keeps published versions unchanged

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28 18:08:24.299435
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('question_sets',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('category_id', sa.Text(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('category_name', sa.Text(), nullable=False),
    sa.Column('category_description', sa.Text(), nullable=False),
    sa.Column('questions', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('source', sa.Text(), nullable=False),
    sa.Column('review', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("jsonb_typeof(questions) = 'array'", name=op.f('ck_question_sets_questions_is_list')),
    sa.CheckConstraint("source IN ('seed', 'generated')", name=op.f('ck_question_sets_source_known')),
    sa.CheckConstraint("status IN ('draft', 'active', 'retired')", name=op.f('ck_question_sets_status_known')),
    sa.CheckConstraint('version >= 1', name=op.f('ck_question_sets_version_positive')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_question_sets')),
    sa.UniqueConstraint('category_id', 'version', name='uq_question_sets_category_id_version')
    )
    op.create_index('uq_question_sets_one_active', 'question_sets', ['category_id'], unique=True, postgresql_where=sa.text("status = 'active'"))
    # A version that is not a draft keeps its content for ever. Only its status may go from active to retired.
    op.execute("""
        CREATE FUNCTION question_sets_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                IF OLD.status <> 'draft' THEN
                    RAISE EXCEPTION 'A published question set cannot be deleted';
                END IF;
                RETURN OLD;
            END IF;
            IF OLD.status <> 'draft' THEN
                IF NEW.category_id IS DISTINCT FROM OLD.category_id
                   OR NEW.version IS DISTINCT FROM OLD.version
                   OR NEW.category_name IS DISTINCT FROM OLD.category_name
                   OR NEW.category_description IS DISTINCT FROM OLD.category_description
                   OR NEW.questions IS DISTINCT FROM OLD.questions
                   OR NEW.source IS DISTINCT FROM OLD.source
                   OR NEW.review IS DISTINCT FROM OLD.review
                   OR NEW.details IS DISTINCT FROM OLD.details
                   OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                    RAISE EXCEPTION 'A published question set cannot be changed, add a new version';
                END IF;
                IF NEW.status = 'draft' THEN
                    RAISE EXCEPTION 'A published question set cannot go back to draft';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("""
        CREATE TRIGGER question_sets_guard BEFORE UPDATE OR DELETE ON question_sets
        FOR EACH ROW EXECUTE FUNCTION question_sets_guard()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER question_sets_guard ON question_sets")
    op.execute("DROP FUNCTION question_sets_guard()")
    op.drop_index('uq_question_sets_one_active', table_name='question_sets', postgresql_where=sa.text("status = 'active'"))
    op.drop_table('question_sets')
