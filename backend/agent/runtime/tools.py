"""
The tool registry. Every tool says what kind it is: "read_only" (it only looks) or "external_action" (it
publishes, sends or changes something outside geora). A tool that acts outside is refused unless the task has been
approved by a person. The refusal is the code's, not the agent's choice.
"""

from collections.abc import Callable
from dataclasses import dataclass

from shared import task_states
from shared.db.repositories import tasks

READ_ONLY = "read_only"
EXTERNAL_ACTION = "external_action"


class ToolRefused(Exception):
    """The tool may not run now. The message is plain and says why."""


class UnknownTool(Exception):
    pass


@dataclass(frozen=True)
class Tool:
    name: str
    kind: str
    run: Callable[..., object]

    def __post_init__(self):
        if self.kind not in (READ_ONLY, EXTERNAL_ACTION):
            raise ValueError(f"Tool {self.name}: kind must be {READ_ONLY} or {EXTERNAL_ACTION}")


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Tool {tool.name} is registered twice")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError:
            raise UnknownTool(name) from None

    def call(self, name: str, task_id: str, idempotency_key: str, **arguments):
        """
        Run a tool for a task. An external action needs the task to be approved right now (the state is read from the
        database at this moment). `idempotency_key` is passed to the tool, so a tool that talks to an outside service can
        send it along and make a repeated call harmless.
        """
        tool = self.get(name)
        if tool.kind == EXTERNAL_ACTION:
            status = tasks.get(task_id).status
            if status != task_states.APPROVED:
                message = f"The tool {name} acts outside geora and the task is not approved (it is {status})"
                tasks.log(task_id, "tool_refused", message, {"tool": name, "status": status})
                raise ToolRefused(message)
        tasks.log(task_id, "tool_called", name, {"kind": tool.kind})
        return tool.run(idempotency_key=idempotency_key, **arguments)
