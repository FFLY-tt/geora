"""
Runs the steps of a task. The code decides the order and the rules; a step is a function that may use tools and
skills. What the runtime guarantees:

- A step that is done is never run again. Its stored output is returned, so its effect happens once.
- A step that fails is counted. After MAX_STEP_TRIES failures the task is failed with one plain sentence.
- A tool that acts outside geora is refused unless the task is approved (tools.py).
- Every model call of a step goes through shared.providers, which refuses it when the workspace has used its monthly
  cap (WorkspaceCapExceeded). The task then stops with that reason and nothing more is spent.
- Every skill a step reads is recorded in the step with the hash of its content.
- Every line of the log carries the task id, and the id is also the run id of the outside calls (api_call_log).
"""

import logging

from agent.runtime.skills import Skill, SkillLibrary
from agent.runtime.tools import ToolRefused, ToolRegistry
from shared import outbound_http, providers, task_states
from shared.db.repositories import tasks

logger = logging.getLogger(__name__)

REASON_CAP = "This workspace has used its monthly spending limit, so the work stopped. Raise the limit or wait for next month."
REASON_PROVIDER = "A service we need refused our request, so the work stopped. Please check the settings."


class StepFailed(Exception):
    """The step did not work. `final` is True when the task was ended as failed because of it."""

    def __init__(self, task_id: str, step: str, reason: str, final: bool):
        super().__init__(reason)
        self.task_id, self.step, self.reason, self.final = task_id, step, reason, final


class StepBusy(Exception):
    """Another worker holds this step right now."""


def _short(error: BaseException) -> str:
    text = " ".join(str(error).split())[:160]
    return f"{type(error).__name__}: {text}" if text else type(error).__name__


class StepContext:
    """What a step function gets: its task, the skills it may read and the tools it may call."""

    def __init__(self, task: tasks.TaskView, step: str, registry: ToolRegistry, library: SkillLibrary):
        self.task, self.step = task, step
        self._registry, self._library = registry, library
        self.used_skills: list[dict] = []

    def skill_catalog(self):
        """The name and description of each skill. Nothing else is read."""
        return self._library.catalog()

    def skill(self, name: str) -> Skill:
        """Read one skill in full and record its name and hash in this step."""
        skill = self._library.load(name)
        record = {"name": skill.name, "hash": skill.content_hash}
        if record not in self.used_skills:
            self.used_skills.append(record)
        return skill

    def tool(self, name: str, **arguments):
        return self._registry.call(name, self.task.id, f"{self.task.id}:{self.step}", **arguments)


class AgentRuntime:
    def __init__(self, registry: ToolRegistry | None = None, library: SkillLibrary | None = None):
        self.registry = registry or ToolRegistry()
        self.library = library or SkillLibrary()

    def run_step(self, task_id: str, step: str, handler) -> dict:
        """
        Run `handler(context) -> dict` as the step `step` of the task, once. Returns the output (the stored one when the
        step was done before). Raises StepFailed, StepBusy, ToolRefused or InvalidMove.
        """
        task = tasks.get(task_id)
        if task.status in task_states.FINAL_STATES:
            raise task_states.InvalidMove(task_id, task.status, f"step {step}")
        state, stored = tasks.claim_step(task_id, step)
        if state == "done":
            tasks.log(task_id, "step_skipped", f"{step} was done before")
            return stored.output or {}
        if state == "busy":
            raise StepBusy(f"{task_id}:{step}")

        context = StepContext(task, step, self.registry, self.library)
        outbound_http.set_run_id(task_id)
        try:
            with providers.workspace_scope(task.workspace_id):
                output = handler(context)
        except ToolRefused as error:
            tasks.release_step(task_id, step, str(error), context.used_skills)
            raise
        except providers.WorkspaceCapExceeded as error:
            tasks.release_step(task_id, step, "workspace cap reached", context.used_skills)
            tasks.log(task_id, "cap_stop", REASON_CAP, {"cap": str(error.cap), "spent": str(error.spent)})
            tasks.fail(task_id, REASON_CAP)
            raise StepFailed(task_id, step, REASON_CAP, final=True) from None
        except providers.ProviderAuthError as error:
            tasks.release_step(task_id, step, str(error), context.used_skills)
            tasks.fail(task_id, REASON_PROVIDER)
            raise StepFailed(task_id, step, REASON_PROVIDER, final=True) from None
        except Exception as error:  # a step may fail in any way; the count decides what happens next
            failed = tasks.fail_step(task_id, step, _short(error), context.used_skills)
            if failed.attempts >= task_states.MAX_STEP_TRIES:
                reason = f"The step {step} did not work after {failed.attempts} tries. Last problem: {_short(error)}"
                tasks.fail(task_id, reason)
                raise StepFailed(task_id, step, reason, final=True) from None
            raise StepFailed(task_id, step, _short(error), final=False) from None

        tasks.finish_step(task_id, step, output, context.used_skills)
        return output
