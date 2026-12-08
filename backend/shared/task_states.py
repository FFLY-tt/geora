"""
The states of an agent task and the moves between them. This is the only place that says which move is allowed;
the repository, the runner and the database check constraint all read it from here.

    proposed -> drafted -> awaiting_approval -> approved -> executed -> measured
    executed -> verified -> measured
    awaiting_approval -> rejected
    any state that is not final -> failed

verified is for a fix ticket of the technical line: the change was found on the live page. It is not the same as measured, which
is for the effect on what AI says, and a verified task can still become measured later.
measured, rejected and failed are final: no move leaves them. The one exception is a task that failed while its draft was being
written: `tasks.reopen` takes it back to proposed on purpose, and the log keeps the history.
"""

PROPOSED = "proposed"
DRAFTED = "drafted"
AWAITING_APPROVAL = "awaiting_approval"
APPROVED = "approved"
EXECUTED = "executed"
VERIFIED = "verified"
MEASURED = "measured"
REJECTED = "rejected"
FAILED = "failed"

ALL_STATES = (PROPOSED, DRAFTED, AWAITING_APPROVAL, APPROVED, EXECUTED, VERIFIED, MEASURED, REJECTED, FAILED)

ALLOWED_MOVES: dict[str, frozenset[str]] = {
    PROPOSED: frozenset({DRAFTED, FAILED}),
    DRAFTED: frozenset({AWAITING_APPROVAL, FAILED}),
    AWAITING_APPROVAL: frozenset({APPROVED, REJECTED, FAILED}),
    APPROVED: frozenset({EXECUTED, FAILED}),
    EXECUTED: frozenset({VERIFIED, MEASURED, FAILED}),
    VERIFIED: frozenset({MEASURED, FAILED}),
    MEASURED: frozenset(),
    REJECTED: frozenset(),
    FAILED: frozenset(),
}

FINAL_STATES = frozenset(state for state, moves in ALLOWED_MOVES.items() if not moves)

# A step that fails this many times ends the task as failed.
MAX_STEP_TRIES = 3


class InvalidMove(Exception):
    """The task cannot move from one state to the other."""

    def __init__(self, task_id: str, current: str, wanted: str):
        super().__init__(f"Task {task_id} cannot move from {current} to {wanted}")
        self.task_id, self.current, self.wanted = task_id, current, wanted


def can_move(current: str, wanted: str) -> bool:
    return wanted in ALLOWED_MOVES.get(current, frozenset())
