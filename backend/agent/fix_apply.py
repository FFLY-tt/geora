"""
Decides, when a customer approves a fix ticket, whether geora applies it by itself through the WordPress plugin. It does when the
workspace has a WordPress connection and the change is one the plugin can make (not robots.txt, which stays a suggestion). The work
runs in the worker (job apply_ticket), so approving only queues it. Queuing twice shares one job.
"""

import logging

from shared import task_states
from shared.db.repositories import agent_jobs, tasks, wordpress as connections

logger = logging.getLogger(__name__)

AUTOMATIC_KINDS = ("json_ld", "faq", "meta", "llms")


def state(task: tasks.TaskView) -> str:
    """
    Where the automatic apply of a ticket is: "", "queued", "done" or "failed". An approved ticket that says queued while no job is
    waiting or running (the tries ran out, or the process stopped) has failed, so the customer is never left without a button.
    """
    auto = ((task.content or {}).get("ticket") or {}).get("auto") or ""
    if auto != "queued" or task.status != task_states.APPROVED:
        return auto
    job = agent_jobs.latest_for_key(f"apply_ticket:{task.id}")
    return "queued" if job is not None and job.status in agent_jobs.ACTIVE else "failed"


def queue(task: tasks.TaskView) -> bool:
    """Queue the automatic apply of an approved ticket. False when the ticket has to be done by hand."""
    ticket = (task.content or {}).get("ticket") or {}
    if not ticket or (ticket.get("expected") or {}).get("kind") not in AUTOMATIC_KINDS:
        return False
    if ticket.get("auto"):
        return False  # asked for already. A second approve request must not hide the manual steps again
    if connections.get_public(task.workspace_id) is None:
        return False
    tasks.update_ticket(task.id, auto="queued")
    job, created = agent_jobs.enqueue("apply_ticket", task.workspace_id, f"apply_ticket:{task.id}", {"task_id": task.id})
    logger.info("Task %s: automatic apply %s (job %s)", task.id, "queued" if created else "already queued", job.id)
    return True
