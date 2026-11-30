"""One MAX source session; context/recovery changes never replenish model turns."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from yleum_api.services.generation.recovery_execution import ExecutionDriver

MAX_AUTHORING_TURNS = 24
MAX_SOURCE_REPAIR_TURNS = 12
AUTHORING_BUDGET_EXHAUSTED = "authoring_budget_exhausted"
REPEATED_GREEN_SOURCE = "repeated_green_source"


def source_session_exhausted(
    steps: int, continuation: ExecutionDriver | None, *, repair: bool,
) -> bool:
    """Reuse saved loop offsets and the run's monotonic fresh-dispatch counter.

    Repair has its own short session. Its saved outer/frame position survives
    replay, while the whole-run counter includes the earlier authoring session.
    An already accepted response is reconciled by the caller before this check.
    """
    execution = getattr(getattr(continuation, "state", None), "execution", None)
    # Restored source context can narrow an agent-stage request. Only entering
    # the coordinator's repair stage gives a separate repair session.
    repair = repair and (execution is None or execution.stage == "finalization")
    limit = MAX_SOURCE_REPAIR_TURNS if repair else MAX_AUTHORING_TURNS
    if not repair and execution is not None:
        steps = max(steps, execution.budget.steps)
    return steps >= limit
