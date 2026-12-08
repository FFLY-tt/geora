"""
Decides, when a customer approves a fix ticket, whether geora applies it by itself through the WordPress plugin. It does when the
workspace has a WordPress connection and the change is one the plugin can make (not robots.txt, which stays a suggestion). The work
runs in the worker (job apply_ticket), so approving only queues it. Queuing twice shares one job.
"""

import logging

from shared.db.repositories import agent_jobs, tasks, wordpress as connections

logger = logging.getLogger(__name__)

AUTOMATIC_KINDS = ("json_ld", "faq", "meta", "llms")


def queue(task: tasks.TaskView) -> bool:
    """Queue the automatic apply of an approved ticket. False when the ticket has to be done by hand."""
    ticket = (task.content or {}).get("ticket") or {}
    if not ticket or (ticket.get("expected") or {}).get("kind") not in AUTOMATIC_KINDS:
        return False
    if connections.get_public(task.workspace_id) is None:
        return False
    tasks.update_ticket(task.id, auto="queued")
    job, created = agent_jobs.enqueue("apply_ticket", task.workspace_id, f"apply_ticket:{task.id}", {"task_id": task.id})
    logger.info("Task %s: automatic apply %s (job %s)", task.id, "queued" if created else "already queued", job.id)
    return True
