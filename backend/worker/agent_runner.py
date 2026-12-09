"""
What the worker does with the agent job queue (shared/db/repositories/agent_jobs.py): planning the tasks of a saved
diagnosis, and writing the draft of a task. A job that cannot succeed (no such diagnosis, a task type with no skill, a
refused key, the monthly cap) ends as failed at once with one plain sentence. Any other failure is tried again later, up
to MAX_ATTEMPTS. Writing is safe to repeat: the steps of a task are stored, so a retry or a restart makes no second draft
and pays for nothing twice.
"""

import logging
import threading
from datetime import datetime, timedelta, timezone

from agent import cache_store, draft_writer, fix_tickets, planning
from agent.connectors import wordpress
from agent.runtime import StepBusy, StepFailed, ToolRefused, ToolRegistry
from shared import outbound_http, providers, secret_box, task_states
from shared.db.models import Workspace
from shared.db.session import session_scope
from shared.db.repositories import agent_jobs, change_requests, results, tasks

logger = logging.getLogger("worker")

HEARTBEAT_SECONDS = 15.0
STALE_AFTER = timedelta(minutes=2)
MAX_ATTEMPTS = 3
RETRY_DELAY = timedelta(seconds=10)
REASON_TOO_MANY_TRIES = "The work did not finish after several tries. Please try again later."
REASON_NO_DIAGNOSIS = "We could not find this diagnosis."
REASON_PROVIDER = "A service we need refused our request, so the work stopped. Please check the settings."


class JobFailed(Exception):
    """The job cannot succeed. `reason` is one plain sentence."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def plan_job(job: agent_jobs.AgentJobView) -> dict:
    """Plan the tasks of one saved diagnosis. Planning the same diagnosis again adds nothing (source keys)."""
    diagnosis_id = str(job.payload.get("diagnosis_id") or "")
    entry = results.entry_by_diagnosis_id(diagnosis_id) if diagnosis_id else None
    if entry is None:
        raise JobFailed(REASON_NO_DIAGNOSIS)
    plan = planning.plan_tasks(entry, diagnosis_id)
    added, existing = planning.save_plan(job.workspace_id, plan)
    logger.info("Diagnosis %s: planned %d new tasks, %d existed, for workspace %s", diagnosis_id, len(added), existing, job.workspace_id)
    return {"diagnosis_id": diagnosis_id, "added": len(added), "existing": existing, "unhandled": len(plan.unhandled)}


def write_draft_job(job: agent_jobs.AgentJobView) -> dict:
    """Write the draft of one task and hand it to the person: drafted, then awaiting approval."""
    task_id = str(job.payload.get("task_id") or "")
    try:
        task = tasks.get(task_id)
    except tasks.TaskNotFound:
        raise JobFailed("We could not find this task.") from None
    if task.workspace_id != job.workspace_id:
        raise JobFailed("This task belongs to another workspace.")
    try:
        draft_writer.write_draft(task_id)
    except draft_writer.DraftNotSupported as error:
        raise JobFailed(str(error)) from None
    except StepFailed as error:
        if error.final:
            raise JobFailed(error.reason) from None
        raise
    except task_states.InvalidMove:
        current = tasks.get(task_id)
        if current.status == task_states.FAILED:
            raise JobFailed(current.failure_reason or "The task failed earlier.") from None
        raise
    current = tasks.get(task_id)
    if current.status == task_states.DRAFTED:
        tasks.move(task_id, task_states.AWAITING_APPROVAL)
    logger.info("Task %s: the draft is ready for a decision", task_id)
    return {"task_id": task_id}


def publish_wordpress_job(job: agent_jobs.AgentJobView) -> dict:
    """
    Put the approved draft of a task on the WordPress site of its workspace, then move the task to executed. Only an approved task is
    published (the registry refuses the tool otherwise). A task that is executed already returns what was stored, so a repeat does
    nothing. A failure leaves the task approved, so the person can press the button again.
    """
    task_id = str(job.payload.get("task_id") or "")
    try:
        task = tasks.get(task_id)
    except tasks.TaskNotFound:
        raise JobFailed("We could not find this task.") from None
    if task.workspace_id != job.workspace_id:
        raise JobFailed("This task belongs to another workspace.")
    if task.status == task_states.EXECUTED:
        return (task.content or {}).get("published") or {}
    registry = ToolRegistry()
    wordpress.register(registry)
    tasks.log(task_id, "publish_started", "WordPress")
    try:
        published = registry.call(wordpress.TOOL_NAME, task_id, f"{task_id}:publish", for_task=task_id)
    except ToolRefused:
        raise JobFailed("This task is not approved, so nothing was published.") from None
    except (secret_box.SecretsKeyMissing, secret_box.SecretsUnreadable) as error:
        tasks.log(task_id, "publish_failed", str(error))
        raise JobFailed(str(error)) from None
    except wordpress.WordPressError as error:
        tasks.log(task_id, "publish_failed", str(error), {"permanent": error.permanent})
        if error.permanent:
            raise JobFailed(str(error)) from None
        raise
    current = tasks.get(task_id)
    tasks.update_content(task_id, {**current.content, "published": published})
    tasks.move(task_id, task_states.EXECUTED)
    tasks.log(task_id, "published", published.get("link") or "", {"post_id": published.get("post_id"), "status": published.get("status")})
    return published


def apply_ticket_job(job: agent_jobs.AgentJobView) -> dict:
    """
    Put an approved fix ticket on the customer's WordPress site through the geora plugin, then move it to executed and ask for the live
    check. When the plugin is missing, too old or refused, the ticket stays approved and becomes a manual one with a plain note, so the
    customer can still do it by hand. Only an approved ticket is applied (the registry refuses the tool otherwise). Repeating is safe.
    """
    task_id = str(job.payload.get("task_id") or "")
    try:
        task = tasks.get(task_id)
    except tasks.TaskNotFound:
        raise JobFailed("We could not find this task.") from None
    if task.workspace_id != job.workspace_id:
        raise JobFailed("This task belongs to another workspace.")
    if task.status != task_states.APPROVED:
        if task.status in (task_states.EXECUTED, task_states.VERIFIED, task_states.MEASURED):
            ticket = (task.content or {}).get("ticket") or {}
            if task.status == task_states.EXECUTED and not ticket.get("verification"):
                # A worker that stopped right after the change may not have asked for the check. Asking twice shares one job.
                agent_jobs.enqueue("verify_ticket", job.workspace_id, f"verify_ticket:{task_id}:0", {"task_id": task_id})
            return {"task_id": task_id, "repeat": True}
        raise JobFailed("This change is not approved.")
    registry = ToolRegistry()
    wordpress.register_apply(registry)
    tasks.log(task_id, "apply_started", "WordPress plugin")
    try:
        applied = registry.call(wordpress.APPLY_TOOL, task_id, f"{task_id}:apply", for_task=task_id)
    except ToolRefused:
        raise JobFailed("This change is not approved.") from None
    except (secret_box.SecretsKeyMissing, secret_box.SecretsUnreadable, wordpress.WordPressError) as error:
        if isinstance(error, wordpress.WordPressError) and not error.permanent:
            tasks.log(task_id, "apply_failed", str(error), {"permanent": False})
            raise
        note = wordpress.note_for(error)
        tasks.update_ticket(task_id, auto="failed", plugin_note=note)
        tasks.log(task_id, "apply_failed", str(error), {"permanent": True})
        logger.warning("Task %s: the plugin could not apply the change, the customer does it by hand (%s)", task_id, type(error).__name__)
        return {"task_id": task_id, "manual": True, "note": note}
    tasks.update_ticket(task_id, auto="done", apply_method="wordpress_plugin", plugin_note="", applied=applied)
    tasks.mark_executed(task_id, "geora")
    agent_jobs.enqueue("verify_ticket", job.workspace_id, f"verify_ticket:{task_id}:0", {"task_id": task_id})
    return {"task_id": task_id, "applied": applied}


def recheck_draft_job(job: agent_jobs.AgentJobView) -> dict:
    """Check the facts of a changed draft again. When it is stored, the customer's request is answered and the draft goes back to the customer."""
    task_id = str(job.payload.get("task_id") or "")
    version = int(job.payload.get("version") or 0)
    try:
        task = tasks.get(task_id)
    except tasks.TaskNotFound:
        raise JobFailed("We could not find this task.") from None
    if task.workspace_id != job.workspace_id:
        raise JobFailed("This task belongs to another workspace.")
    try:
        checked = draft_writer.recheck_draft(task_id, version)
    except draft_writer.DraftNotSupported as error:
        raise JobFailed(str(error)) from None
    if not checked["stored"]:
        raise JobFailed("The draft was changed again while it was checked. Please check it again.")
    change_requests.resolve(task_id, version)
    logger.info("Task %s: checked again at version %s, %d claims without a fact", task_id, version, len(checked["unsupported"]))
    return {"task_id": task_id, "version": version, "unsupported": len(checked["unsupported"])}


def make_fix_tickets_job(job: agent_jobs.AgentJobView) -> dict:
    """
    Read the website of a workspace and make its fix tickets (agent/fix_tickets.py). The tickets are ready for the customer when they
    are stored. Safe to repeat: the tickets of one page and type exist once (source key), and the made tickets are kept for a day,
    so a retry of the job opens no page again and asks the model for nothing twice. A run that had no model is the exception: it is
    not kept, so a later run reads the site again.
    """
    with session_scope() as session:
        workspace = session.get(Workspace, job.workspace_id)
        name, domain = (workspace.name, workspace.domain) if workspace else ("", "")
    if not domain:
        raise JobFailed("This company has no website address yet.")
    outbound_http.set_run_id(job.id)
    key = f"{job.workspace_id}:{domain}"
    made = cache_store.get_cached(fix_tickets.CACHE_NAME, key)
    if made is None:
        try:
            with providers.workspace_scope(job.workspace_id):
                made = fix_tickets.make_tickets(domain, name, job.workspace_id)
        except fix_tickets.SiteUnreachable as error:
            raise JobFailed(str(error)) from None
        # A run without a model is not kept: the team fixes the model and asks again, and gets the descriptions that day.
        if all(item["why"] != fix_tickets.SKIP_NO_MODEL for item in made.get("skipped") or []):
            made = cache_store.save_cached(fix_tickets.CACHE_NAME, key, made)
    added = 0
    for item in made["tickets"]:
        if tasks.create_ticket(job.workspace_id, fix_tickets.TICKET_KIND, item["title"], item["content"], item["source_key"]) is not None:
            added += 1
    existing = len(made["tickets"]) - added
    logger.info("Workspace %s: %d fix tickets made, %d existed, model %s, %s pages opened", job.workspace_id, added, existing, made.get("model"), made.get("pages_opened"))
    return {"added": added, "existing": existing, "found": len(made["tickets"]), "model": made.get("model"), "pages_opened": made.get("pages_opened"), "skipped": made.get("skipped") or []}


def verify_ticket_job(job: agent_jobs.AgentJobView) -> dict:
    """
    Open the live page of a ticket the customer says is changed, and check that the change is on it. A pass moves the task to verified.
    A fail leaves it executed with a plain reason. A ticket is checked at most VERIFY_MAX_CHECKS times. Checking again is safe.
    """
    task_id = str(job.payload.get("task_id") or "")
    try:
        task = tasks.get(task_id)
    except tasks.TaskNotFound:
        raise JobFailed("We could not find this task.") from None
    if task.workspace_id != job.workspace_id:
        raise JobFailed("This task belongs to another workspace.")
    ticket = (task.content or {}).get("ticket") or {}
    if not ticket:
        raise JobFailed("This task is not a fix ticket.")
    if task.status != task_states.EXECUTED:
        if task.status in (task_states.VERIFIED, task_states.MEASURED):
            return {"task_id": task_id, "passed": True, "repeat": True}
        raise JobFailed("This change is not marked as made yet.")
    if int((ticket.get("verification") or {}).get("checks") or 0) >= fix_tickets.VERIFY_MAX_CHECKS:
        raise JobFailed("We have checked this change several times. Please ask our team to look at it.")
    outbound_http.set_run_id(task_id)
    try:
        verdict = fix_tickets.verify(ticket)
    except Exception as error:  # a check that breaks still counts as a check, so the limit of checks holds
        logger.exception("Task %s: the check broke (%s)", task_id, type(error).__name__)
        verdict = fix_tickets.Verdict(False, "We could not check this change. Please try again later.", datetime.now(timezone.utc).isoformat(), "")
    tasks.record_verification(task_id, {"passed": verdict.passed, "reason": verdict.reason, "checked_at": verdict.checked_at, "after": verdict.after})
    logger.info("Task %s: the change was %s on the live page", task_id, "found" if verdict.passed else "not found")
    return {"task_id": task_id, "passed": verdict.passed}


HANDLERS = {"plan": plan_job, "write_draft": write_draft_job, "publish_wordpress": publish_wordpress_job, "recheck_draft": recheck_draft_job,
            "make_fix_tickets": make_fix_tickets_job, "verify_ticket": verify_ticket_job, "apply_ticket": apply_ticket_job}


class _Heartbeat:
    def __init__(self, job_id: str, worker_id: str, every: float):
        self._job_id, self._worker_id, self._every = job_id, worker_id, every
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=f"agent-heartbeat-{job_id[:8]}", daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc_info):
        self._done.set()
        self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._done.wait(self._every):
            try:
                agent_jobs.heartbeat(self._job_id, self._worker_id)
            except agent_jobs.LostJob:
                return
            except Exception as error:
                logger.warning("Agent job %s: heartbeat not written (%s)", self._job_id, type(error).__name__)


def process(job: agent_jobs.AgentJobView, worker_id: str, heartbeat_seconds: float = HEARTBEAT_SECONDS) -> str:
    """Run one claimed job to its end. Returns done, retry, failed or lost."""
    label = f"Agent job {job.id} ({job.kind})"
    try:
        with _Heartbeat(job.id, worker_id, heartbeat_seconds):
            result = HANDLERS[job.kind](job)
        agent_jobs.finish(job.id, worker_id, result)
        logger.info("%s: done", label)
        return "done"
    except agent_jobs.LostJob:
        logger.warning("%s: this worker no longer owns the job", label)
        return "lost"
    except JobFailed as error:
        agent_jobs.fail(job.id, worker_id, error.reason)
        logger.error("%s: failed, %s", label, error.reason)
        return "failed"
    except providers.ProviderAuthError:
        agent_jobs.fail(job.id, worker_id, REASON_PROVIDER)
        return "failed"
    except Exception as error:
        busy = isinstance(error, StepBusy)
        logger.warning("%s: a step did not finish (%s)", label, type(error).__name__) if busy else logger.exception("%s: a step failed (%s)", label, type(error).__name__)
        try:
            status = agent_jobs.retry_later(job.id, worker_id, RETRY_DELAY * (job.attempts + 1), MAX_ATTEMPTS, REASON_TOO_MANY_TRIES)
        except agent_jobs.LostJob:
            return "lost"
        return "failed" if status == "failed" else "retry"


def run_once(worker_id: str, heartbeat_seconds: float = HEARTBEAT_SECONDS) -> str | None:
    """Put back jobs whose worker is lost, take one job and run it. None when no job is due."""
    for job_id in agent_jobs.requeue_stale(STALE_AFTER, MAX_ATTEMPTS, REASON_TOO_MANY_TRIES):
        logger.warning("Agent job %s: no heartbeat, put back in the queue or failed", job_id)
    job = agent_jobs.claim_next(worker_id)
    if job is None:
        return None
    logger.info("Agent job %s (%s): taken by %s", job.id, job.kind, worker_id)
    return process(job, worker_id, heartbeat_seconds)
