"""
Table definitions. The migrations in backend/migrations are the source of truth for the live schema;
a test checks that they and these models describe the same tables.

Rules: every time is timestamptz in UTC. Structured results are JSONB. A cache that can expire has
an expires_at column, and readers compare it with the clock. Nothing deletes old rows on a timer.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from shared.task_states import ALL_STATES

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Workspace(Base):
    """One customer account area."""

    __tablename__ = "workspaces"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    domain: Mapped[str | None] = mapped_column(Text, unique=True)
    monthly_cost_cap_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    settings: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("monthly_cost_cap_usd IS NULL OR monthly_cost_cap_usd >= 0", name="cap_not_negative"),
    )


class DiagnosisResult(Base):
    """A finished diagnosis for one domain. Rows are only added. The newest row of a domain is the current one."""

    __tablename__ = "diagnosis_results"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # One diagnosis run. A retry of the same run cannot add a second row.
    diagnosis_id: Mapped[str] = mapped_column(Text, unique=True)
    domain: Mapped[str] = mapped_column(Text)
    result: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_diagnosis_results_domain_created_at", "domain", text("created_at DESC"), text("id DESC")),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
    )


class Lead(Base):
    """An email left to unlock the details. One row per email and domain."""

    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    email: Mapped[str] = mapped_column(Text)
    email_key: Mapped[str] = mapped_column(Text, Computed("lower(email)", persisted=True))
    company_name: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(Text)
    dimensions: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("email_key", "domain", name="uq_leads_email_key_domain"),
        CheckConstraint("char_length(email) BETWEEN 3 AND 320 AND position('@' in email) > 1", name="email_shape"),
    )


class ApiCallLog(Base):
    """One row per call to an outside service. The table exists now. T1.1 starts writing to it."""

    __tablename__ = "api_call_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    diagnosis_id: Mapped[str | None] = mapped_column(Text)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id", ondelete="SET NULL"))
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    purpose: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    response_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # The cost we record: what the provider says when it says it, else our estimate from the price table.
    # Empty when neither is known.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    # Our own estimate from the price table, kept next to the provider's number so the two can be compared.
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    # "provider" or "price_table". Empty when the cost is empty.
    cost_source: Mapped[str | None] = mapped_column(Text)
    # Prompt tokens that were served from the provider's cache, when the answer says so.
    tokens_cache_hit: Mapped[int | None] = mapped_column(Integer)
    # The web searches a grounded answer made, as the provider reports them. They are billed apart from the tokens.
    search_queries: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_api_call_log_diagnosis_id", "diagnosis_id"),
        Index("ix_api_call_log_created_at", "created_at"),
        Index("ix_api_call_log_workspace_id_created_at", "workspace_id", "created_at"),
        CheckConstraint("cost_usd IS NULL OR cost_usd >= 0", name="cost_not_negative"),
        CheckConstraint("estimated_cost_usd IS NULL OR estimated_cost_usd >= 0", name="estimate_not_negative"),
        CheckConstraint("cost_source IS NULL OR cost_source IN ('provider', 'price_table')", name="cost_source_known"),
    )


class Judgment(Base):
    """A cached model judgment. The first one stored for an input stays. expires_at is empty when it never expires."""

    __tablename__ = "judgments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    namespace: Mapped[str] = mapped_column(Text)
    cache_key: Mapped[str] = mapped_column(Text)
    result: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (UniqueConstraint("namespace", "cache_key", name="uq_judgments_namespace_cache_key"),)


class CompanyCategory(Base):
    """Which category a company belongs to. Written once per company and never changed."""

    __tablename__ = "company_categories"

    domain: Mapped[str] = mapped_column(Text, primary_key=True)
    category_id: Mapped[str] = mapped_column(Text)
    company_name: Mapped[str] = mapped_column(Text, server_default="")
    assignment: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_company_categories_category_id", "category_id"),)


class QuestionSet(Base):
    """
    One version of the buyer questions of a category. A version that is not a draft cannot be changed or
    deleted (a trigger in the migration enforces it): a new set of questions is a new version. At most one
    version of a category is active, and the diagnosis uses that one.
    """

    __tablename__ = "question_sets"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    category_id: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    category_name: Mapped[str] = mapped_column(Text)
    category_description: Mapped[str] = mapped_column(Text)
    questions: Mapped[list] = mapped_column(JSONB)
    # draft, active or retired.
    status: Mapped[str] = mapped_column(Text)
    # seed (from state/question_sets.json) or generated (made by the service).
    source: Mapped[str] = mapped_column(Text)
    # What the review found: the quality status (frozen or needs_attention) and the automatic check results.
    review: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # Everything else the version record carries: dates, model, method version, which version it extends.
    details: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("category_id", "version", name="uq_question_sets_category_id_version"),
        Index("uq_question_sets_one_active", "category_id", unique=True, postgresql_where=text("status = 'active'")),
        Index("uq_question_sets_one_draft", "category_id", unique=True, postgresql_where=text("status = 'draft'")),
        CheckConstraint("status IN ('draft', 'active', 'retired')", name="status_known"),
        CheckConstraint("source IN ('seed', 'generated')", name="source_known"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("jsonb_typeof(questions) = 'array'", name="questions_is_list"),
    )


class AgentResult(Base):
    """A stored answer of the agent routes (technical package, answer capsules), fresh until expires_at. Rows are only added."""

    __tablename__ = "agent_results"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    cache_name: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(Text)
    result: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_agent_results_cache_name_domain_created_at", "cache_name", "domain", text("created_at DESC"), text("id DESC")),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
    )


class DiagnosisJob(Base):
    """
    One free diagnosis as a job. The id is the diagnosis id: the same text is the id in the URL, in the call log and
    in diagnosis_results. At most one queued or running job exists for one job_key (a partial unique index), so two
    identical requests at the same time share one job.
    """

    __tablename__ = "diagnosis_jobs"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    job_key: Mapped[str] = mapped_column(Text)
    company_name: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(Text)
    # The competitors the asker typed, already parsed. They are not part of the key.
    competitors: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # The answer engine the job was started for. The daily limit of an engine counts the jobs of the day by it.
    answer_engine: Mapped[str] = mapped_column(Text, server_default="perplexity")
    # queued, running, waiting_review (the kind of product is new and its questions wait for a person), done or failed.
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    step: Mapped[str | None] = mapped_column(Text)
    progress_text: Mapped[str] = mapped_column(Text, server_default="")
    progress_percent: Mapped[int] = mapped_column(Integer, server_default="0")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    locked_by: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    error_reason: Mapped[str | None] = mapped_column(Text)
    # The category whose questions this job waits for (status waiting_review).
    category_id: Mapped[str | None] = mapped_column(Text)
    # Where to send the result once it is ready, left by the visitor who waited. notified_at is set when it was sent.
    notify_email: Mapped[str | None] = mapped_column(Text)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who asked for it: "free" is a visitor of the free page (its cost is held to the free budget and its IP places), "prospect" is a report
    # the team ordered for a company (its cost is held to the prospect budget).
    source: Mapped[str] = mapped_column(Text, server_default="free")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("source IN ('free', 'prospect')", name="source_known"),
        Index("uq_diagnosis_jobs_one_active_per_key", "job_key", unique=True, postgresql_where=text("status IN ('queued', 'running', 'waiting_review')")),
        Index("ix_diagnosis_jobs_status_run_after", "status", "run_after"),
        Index("ix_diagnosis_jobs_waiting_category", "category_id", postgresql_where=text("status = 'waiting_review'")),
        CheckConstraint("status IN ('queued', 'running', 'waiting_review', 'done', 'failed')", name="status_known"),
        CheckConstraint("progress_percent BETWEEN 0 AND 100", name="percent_in_range"),
        CheckConstraint("attempts >= 0", name="attempts_not_negative"),
    )


class ProspectReport(Base):
    """
    A diagnosis of a company that did not ask for it, with a share link. The token is the link: random, 43 characters, never built from the
    company. A link ends at expires_at or when the team closes it. The page counts how often it was opened and when, and nothing about who.
    """

    __tablename__ = "prospect_reports"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    token: Mapped[str] = mapped_column(Text, unique=True)
    company_name: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(Text)
    category_id: Mapped[str] = mapped_column(Text)
    # The diagnosis behind the link: a job of source "prospect", or a stored result that was reused.
    diagnosis_id: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    open_count: Mapped[int] = mapped_column(Integer, server_default="0")
    first_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_prospect_reports_domain", "domain"),
        Index("ix_prospect_reports_diagnosis_id", "diagnosis_id"),
        CheckConstraint("open_count >= 0", name="open_count_not_negative"),
    )


class DiagnosisJobStep(Base):
    """
    The stored output of one finished step of a job. Writing a step is an upsert on (job_id, step), and a job
    that starts again skips every step that has a row here, so a paid call is not repeated. A separate table
    keeps the job row small and the queue scan fast.
    """

    __tablename__ = "diagnosis_job_steps"

    job_id: Mapped[str] = mapped_column(ForeignKey("diagnosis_jobs.id", ondelete="CASCADE"), primary_key=True)
    step: Mapped[str] = mapped_column(Text, primary_key=True)
    output: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def _in_list(column: str, values) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


# A source key is unique among the tasks of a workspace. A fix ticket that has ended no longer holds its key, so a new ticket can be
# made for the same page later (tasks.create_ticket says when). Other tasks keep their key for good. Migration 0031 holds the same text.
TASK_SOURCE_KEY_WHERE = "source_key IS NOT NULL AND NOT (kind = 'ai-readability-fix' AND status IN ('verified', 'measured', 'rejected', 'failed'))"


class Task(Base):
    """
    One piece of work of the digital employee, for example one article. `status` moves only along the paths of
    shared/task_states.py. `content` is the draft a person approves. It can still be edited, which is why the
    approval keeps its own copy.
    """

    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, server_default="")
    status: Mapped[str] = mapped_column(Text, server_default="proposed")
    content: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # One plain sentence, set when the task is failed.
    failure_reason: Mapped[str | None] = mapped_column(Text)
    # Where a planned task comes from, for example "<diagnosis id>:list-inclusion:<page>". Planning the same diagnosis again
    # finds the same key and adds nothing. Empty for a task a person made by hand.
    source_key: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint(_in_list("status", ALL_STATES), name="status_known"),
        Index("ix_tasks_status", "status"),
        Index("uq_tasks_workspace_source_key", "workspace_id", "source_key", unique=True, postgresql_where=text(TASK_SOURCE_KEY_WHERE)),
    )


class TaskStep(Base):
    """
    One step of a task. A step that is done is never run again: its stored output is returned instead, so the
    effect happens once. `lease_until` stops two workers from running the same step at the same moment. The skills
    the step used are recorded with the hash of their content, so it is known afterwards which version was read.
    """

    __tablename__ = "task_steps"

    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    step: Mapped[str] = mapped_column(Text, primary_key=True)
    # running, done or failed.
    status: Mapped[str] = mapped_column(Text, server_default="running")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    output: Mapped[dict | None] = mapped_column(JSONB)
    skills: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    error: Mapped[str | None] = mapped_column(Text)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("status IN ('running', 'done', 'failed')", name="status_known"),
        CheckConstraint("attempts >= 0", name="attempts_not_negative"),
    )


class Approval(Base):
    """
    The decision of a person on a task: who, when, what, and a copy of the content as it was when they decided.
    Later edits of the task do not change this copy. One decision per task: a second click returns the first.
    """

    __tablename__ = "approvals"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"))
    approver: Mapped[str] = mapped_column(Text)
    # The signed in person who decided. Empty for a decision made with the admin token and for decisions made before sign in existed.
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decision: Mapped[str] = mapped_column(Text)
    content_seen: Mapped[dict] = mapped_column(JSONB)
    # Why a task was rejected. Required for a rejection, empty for an approval.
    reason: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("task_id", name="uq_approvals_task_id"),
        CheckConstraint("decision IN ('approved', 'rejected')", name="decision_known"),
        CheckConstraint("decision <> 'rejected' OR btrim(coalesce(reason, '')) <> ''", name="rejection_has_reason"),
    )


class ChangeRequest(Base):
    """
    A customer asked for changes to a draft instead of approving it. The reason is shown to the team on the task page. The draft
    leaves the customer's list until the team has changed it and checked it again (resolved_at). Only one request is open per task, so a
    second click shares the first.
    """

    __tablename__ = "change_requests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"))
    # The version of the draft the customer looked at.
    version: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    requested_by: Mapped[str] = mapped_column(Text)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The version of the draft that answers the request.
    resolved_version: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (
        Index("uq_change_requests_one_open", "task_id", unique=True, postgresql_where=text("resolved_at IS NULL")),
        CheckConstraint("btrim(reason) <> ''", name="reason_not_empty"),
    )


class TaskVersion(Base):
    """
    One saved version of the draft of a task. Version 1 is the draft the writer made, and every edit adds the next number.
    Old versions are never changed or removed. The task keeps the newest one in its content.
    """

    __tablename__ = "task_versions"

    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    draft: Mapped[dict] = mapped_column(JSONB)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (CheckConstraint("version >= 1", name="version_positive"),)


class AgentJob(Base):
    """
    One piece of background work for the digital employee: planning the tasks of a diagnosis, or writing the draft of a
    task. It is a queue like diagnosis_jobs: a worker takes a job with SKIP LOCKED, keeps a heartbeat, and a job whose
    worker is lost goes back. At most one queued or running job exists for one job_key, so a double click shares one job.
    """

    __tablename__ = "agent_jobs"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    # plan, write_draft, publish_wordpress, recheck_draft, make_fix_tickets, verify_ticket or apply_ticket.
    kind: Mapped[str] = mapped_column(Text)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="RESTRICT"))
    job_key: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # queued, running, waiting_review (the kind of product is new and its questions wait for a person), done or failed.
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    locked_by: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    result: Mapped[dict | None] = mapped_column(JSONB)
    error_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("uq_agent_jobs_one_active_per_key", "job_key", unique=True, postgresql_where=text("status IN ('queued', 'running')")),
        Index("ix_agent_jobs_status_run_after", "status", "run_after"),
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="status_known"),
        CheckConstraint("kind IN ('plan', 'write_draft', 'publish_wordpress', 'recheck_draft', 'make_fix_tickets', 'verify_ticket', 'apply_ticket')", name="kind_known"),
        CheckConstraint("attempts >= 0", name="attempts_not_negative"),
    )


class QuestionDraftJob(Base):
    """
    The work of making the draft of a question set, so the page does not wait for one long request. A worker takes it with
    SKIP LOCKED and keeps a heartbeat, like diagnosis_jobs. At most one queued or running job exists for a category, so a double
    click shares one job. `done` of `total` questions are kept so far, and `text` is the plain sentence about what is going on.
    """

    __tablename__ = "question_draft_jobs"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    category_id: Mapped[str] = mapped_column(Text)
    # make: a new draft. remake: a new draft in the place of the current one, which has the revision the page loaded.
    kind: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(Text, server_default="admin")
    revision: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    locked_by: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    done: Mapped[int] = mapped_column(Integer, server_default="0")
    total: Mapped[int] = mapped_column(Integer, server_default="15")
    result: Mapped[dict | None] = mapped_column(JSONB)
    error_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("uq_question_draft_jobs_one_active_per_category", "category_id", unique=True, postgresql_where=text("status IN ('queued', 'running')")),
        Index("ix_question_draft_jobs_status_run_after", "status", "run_after"),
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="status_known"),
        CheckConstraint("kind IN ('make', 'remake')", name="kind_known"),
        CheckConstraint("attempts >= 0 AND done >= 0 AND total >= 0", name="counts_not_negative"),
    )


class WordpressConnection(Base):
    """
    The WordPress site of a workspace: its address, the user name and the application password. The password is kept encrypted
    (shared/secret_box.py) and is never returned by the api or written to a log. `publish_status` is draft (the customer looks at
    the post in WordPress first, the default) or publish (the post goes live at once).
    """

    __tablename__ = "wordpress_connections"

    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    site_url: Mapped[str] = mapped_column(Text)
    username: Mapped[str] = mapped_column(Text)
    password_encrypted: Mapped[str] = mapped_column(Text)
    publish_status: Mapped[str] = mapped_column(Text, server_default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (CheckConstraint("publish_status IN ('draft', 'publish')", name="publish_status_known"),)


class CategoryCompetitors(Base):
    """
    The competitors of one category that tier 3 questions may name. `candidates` is what was found (names found in AI answers,
    the known list, and names added by hand), `selected` is what the founder kept. Tier 3 questions use `selected`
    and only when the status is approved.
    """

    __tablename__ = "category_competitors"

    category_id: Mapped[str] = mapped_column(Text, primary_key=True)
    candidates: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    selected: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # Other ways to write the name of one competitor: {main name: [alias, ...]}. Questions use the main name. A mention of any
    # alias counts as a mention of the competitor.
    aliases: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # The words of the category, like "CRM". Every question must have one of them, because each question is sent to the AI alone.
    category_terms: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(Text, server_default="candidates")
    method_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (CheckConstraint("status IN ('candidates', 'approved')", name="status_known"),)


class QuestionSetReview(Base):
    """What people did to a question set draft: who, when and what. Rows are only added."""

    __tablename__ = "question_set_reviews"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    category_id: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    actor: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_question_set_reviews_category_id", "category_id", "id"),)


class TaskLog(Base):
    """What happened to a task, in order. Every line carries the task id."""

    __tablename__ = "task_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(Text)
    message: Mapped[str] = mapped_column(Text, server_default="")
    details: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_task_log_task_id", "task_id", "id"),)


class WorkspaceFact(Base):
    """
    One fact about a workspace's product, with where it comes from. A claim in a draft is only accepted when a fact
    here supports it. One row per (workspace, field): the value is replaced when the fact changes, and `checked_at` says
    when a person last confirmed it.
    """

    __tablename__ = "workspace_facts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    field: Mapped[str] = mapped_column(Text)
    value: Mapped[str] = mapped_column(Text)
    # A web address or a plain note, for example "founder, 2026-11-29". Never empty: a fact without a source is not a fact.
    source: Mapped[str] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    added_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("workspace_id", "field", name="uq_workspace_facts_workspace_id_field"),
        CheckConstraint("btrim(field) <> '' AND btrim(value) <> '' AND btrim(source) <> ''", name="not_blank"),
    )


class BrandVoice(Base):
    """How a workspace wants to sound. One row per workspace."""

    __tablename__ = "brand_voices"

    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    tone: Mapped[str] = mapped_column(Text, server_default="")
    use_words: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    avoid_words: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    example: Mapped[str] = mapped_column(Text, server_default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TrackingSet(Base):
    """
    The 30 questions of paid tracking for one workspace: the 15 approved category questions word for word, and 15 questions
    about the customer's own use cases. A version that is not a draft cannot be changed or deleted (a trigger enforces it).
    At most one version is active, at most one is a draft and at most one is `previous`: the old version that still runs
    next to a new one for a while, so the trend can be joined.
    """

    __tablename__ = "tracking_sets"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    # draft, active or retired.
    status: Mapped[str] = mapped_column(Text)
    # The category set the first 15 questions came from.
    category_id: Mapped[str] = mapped_column(Text)
    category_version: Mapped[int] = mapped_column(Integer)
    # [{text, tier, origin (category or customer), skipped}] in order: 15 of the category, then 15 of the customer.
    questions: Mapped[list] = mapped_column(JSONB)
    details: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("workspace_id", "version", name="uq_tracking_sets_workspace_id_version"),
        Index("uq_tracking_sets_one_active", "workspace_id", unique=True, postgresql_where=text("status = 'active'")),
        Index("uq_tracking_sets_one_draft", "workspace_id", unique=True, postgresql_where=text("status = 'draft'")),
        Index("uq_tracking_sets_one_previous", "workspace_id", unique=True, postgresql_where=text("status = 'previous'")),
        CheckConstraint("status IN ('draft', 'active', 'previous', 'retired')", name="status_known"),
        CheckConstraint("jsonb_typeof(questions) = 'array'", name="questions_is_list"),
    )


class BrandCheck(Base):
    """
    One brand check of a workspace: three fixed questions that name the customer, asked once each to the answer engine, and what
    was found in the answers (claims against the fact library, the tone, the pages the answers used). It is a queue row and its
    result in one, like question_draft_jobs. It is kept apart from paid tracking on purpose: these answers are never counted in
    a mention rate or a trend, and nothing in the tracking tables points at this table.
    """

    __tablename__ = "brand_checks"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    actor: Mapped[str] = mapped_column(Text, server_default="admin")
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    locked_by: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # The engine that answered (ANSWER_ENGINE when the check ran).
    engine: Mapped[str | None] = mapped_column(Text)
    # [{question, answer_text, citations, model_version, claims: [{claim, quote, verdict, fact_field, reason}]}], one for each question.
    answers: Mapped[list | None] = mapped_column(JSONB)
    # positive, neutral or negative, with one plain sentence about why.
    tone: Mapped[str | None] = mapped_column(Text)
    tone_reason: Mapped[str | None] = mapped_column(Text)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    calls: Mapped[int | None] = mapped_column(Integer)
    error_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("uq_brand_checks_one_active_per_workspace", "workspace_id", unique=True, postgresql_where=text("status IN ('queued', 'running')")),
        Index("ix_brand_checks_status_run_after", "status", "run_after"),
        Index("ix_brand_checks_workspace_id_created_at", "workspace_id", text("created_at DESC")),
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="status_known"),
        CheckConstraint("tone IS NULL OR tone IN ('positive', 'neutral', 'negative')", name="tone_known"),
        CheckConstraint("attempts >= 0", name="attempts_not_negative"),
    )


class TrackingRound(Base):
    """
    One measurement of a tracking set: every question asked 3 times. `seq` 1 and 2 are the two rounds of the baseline. A worker
    takes a round like a diagnosis job; the answers are stored one by one, so a round that starts again asks only what is missing.
    """

    __tablename__ = "tracking_rounds"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    set_id: Mapped[int] = mapped_column(ForeignKey("tracking_sets.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(Text, server_default="baseline")
    seq: Mapped[int] = mapped_column(Integer)
    engine: Mapped[str] = mapped_column(Text)
    # queued, running, done, failed, or skipped (a weekly round that was not run, with the reason in error_reason).
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    # The week of a weekly round, like 2026-W49. One round per set and week: the unique index makes a second one impossible.
    period_key: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    locked_by: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    error_reason: Mapped[str | None] = mapped_column(Text)
    # What the round found: mentions, answers, rate, normal range, per question counts, cost, time, model versions.
    summary: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("set_id", "kind", "seq", name="uq_tracking_rounds_set_id_kind_seq"),
        Index("ix_tracking_rounds_status_run_after", "status", "run_after"),
        Index("uq_tracking_rounds_set_period", "set_id", "period_key", unique=True, postgresql_where=text("period_key IS NOT NULL")),
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed', 'skipped')", name="status_known"),
        CheckConstraint("seq >= 1", name="seq_positive"),
        CheckConstraint("attempts >= 0", name="attempts_not_negative"),
    )


class TrackingAnswer(Base):
    """One answer to one question in one round. Added once and never changed: it is the raw data the customer may look at."""

    __tablename__ = "tracking_answers"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    round_id: Mapped[str] = mapped_column(ForeignKey("tracking_rounds.id", ondelete="RESTRICT"))
    question_index: Mapped[int] = mapped_column(Integer)
    sample: Mapped[int] = mapped_column(Integer)
    answer_text: Mapped[str] = mapped_column(Text)
    citations: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # True or False. Empty when the answer could not be classified (it counts neither way).
    is_hit: Mapped[bool | None] = mapped_column()
    classification: Mapped[str] = mapped_column(Text, server_default="")
    # The model name and version the provider sent back with this answer.
    model_version: Mapped[str] = mapped_column(Text, server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("round_id", "question_index", "sample", name="uq_tracking_answers_round_id_question_index_sample"),
        CheckConstraint("sample >= 1", name="sample_positive"),
    )


class TrackingBaseline(Base):
    """The locked baseline of a tracking set: its two rounds, their summary and the wobble between them. Never changed, never deleted."""

    __tablename__ = "tracking_baselines"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    set_id: Mapped[int] = mapped_column(ForeignKey("tracking_sets.id", ondelete="RESTRICT"), unique=True)
    round_ids: Mapped[list] = mapped_column(JSONB)
    # Question set version, engine, model versions, the dates of both rounds.
    meta: Mapped[dict] = mapped_column(JSONB)
    # The combined rate and its normal range, and the difference between the two rounds.
    summary: Mapped[dict] = mapped_column(JSONB)
    locked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TrackingSchedule(Base):
    """
    The weekly tracking of one workspace. A row exists once the baseline is locked. `weekday` is 0 for Monday to 6 for Sunday,
    in `timezone`. While a new question set runs next to the old one, `parallel_set_id` is the old set and `parallel_until` is
    the time the old set is retired.
    """

    __tablename__ = "tracking_schedules"

    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    # active or paused.
    state: Mapped[str] = mapped_column(Text, server_default="active")
    weekday: Mapped[int] = mapped_column(Integer, server_default="0")
    hour: Mapped[int] = mapped_column(Integer, server_default="9")
    timezone: Mapped[str] = mapped_column(Text, server_default="America/Toronto")
    # No round is made for a slot before this time.
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    parallel_set_id: Mapped[int | None] = mapped_column(ForeignKey("tracking_sets.id", ondelete="RESTRICT"))
    parallel_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("state IN ('active', 'paused')", name="state_known"),
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_range"),
        CheckConstraint("hour BETWEEN 0 AND 23", name="hour_range"),
    )


class UsageCounter(Base):
    """
    A count per scope, key and UTC day, for the limits against abuse and cost: new free diagnoses per IP (the key is a salted hash, never the
    address), emails and review requests per IP, and calls per provider. The row is added or raised by one atomic statement that also
    checks the limit, so two requests at once cannot both take the last place.
    """

    __tablename__ = "usage_counters"

    scope: Mapped[str] = mapped_column(Text, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    count: Mapped[int] = mapped_column(Integer, server_default="0")

    __table_args__ = (CheckConstraint("count >= 0", name="count_not_negative"),)


class User(Base):
    """A person who can sign in. `owner` is the founder or the team (they open /admin); `member` is a customer."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Lower case. One user for each email.
    email: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text, server_default="")
    # The id Google gives the person ("sub"). Set at the first login and checked at every next one.
    google_sub: Mapped[str | None] = mapped_column(Text, unique=True)
    role: Mapped[str] = mapped_column(Text, server_default="member")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("role IN ('owner', 'member')", name="role_known"),
        CheckConstraint("email = lower(btrim(email)) AND email <> ''", name="email_clean"),
    )


class WorkspaceMember(Base):
    """An invitation and a membership in one: this email may sign in and see this workspace. One user can be in many workspaces."""

    __tablename__ = "workspace_members"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    email: Mapped[str] = mapped_column(Text)
    invited_by: Mapped[str] = mapped_column(Text, server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("workspace_id", "email", name="uq_workspace_members_workspace_id_email"),
        Index("ix_workspace_members_email", "email"),
        CheckConstraint("email = lower(btrim(email)) AND email <> ''", name="email_clean"),
    )


class LoginSession(Base):
    """A signed in browser. The cookie holds a random token; only its hash is kept here, so a copy of the table cannot sign anyone in."""

    __tablename__ = "login_sessions"

    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_login_sessions_user_id", "user_id"), Index("ix_login_sessions_expires_at", "expires_at"))


class OAuthLogin(Base):
    """One login that has started and not come back yet. It is used once: the callback deletes the row."""

    __tablename__ = "oauth_logins"

    state_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    code_verifier: Mapped[str] = mapped_column(Text)
    nonce: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_oauth_logins_expires_at", "expires_at"),)


class BackupRun(Base):
    """One run of the nightly backup (deploy/backup.sh). The health check reads the newest good one, so a backup that stopped shows up."""

    __tablename__ = "backup_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ok: Mapped[bool] = mapped_column(Boolean, server_default="false")
    detail: Mapped[str] = mapped_column(Text, server_default="")

    __table_args__ = (Index("ix_backup_runs_ok_finished_at", "ok", "finished_at"),)
