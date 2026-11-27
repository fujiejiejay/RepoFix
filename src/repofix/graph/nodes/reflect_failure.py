"""Give the single agent public failure deltas, not private-check details."""
import json

from langgraph.runtime import Runtime

from ...services.execution import Execution, Halt
from ..state import GraphState


def reflect_failure(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    if ctx.run.no_progress >= 2:
        raise Halt("verification_failed", "Two candidate iterations made no visible progress")
    ctx.run.messages.append({"role": "user", "content": json.dumps({
        "instruction": "Visible verification failed. Review the delta, update_plan if the hypothesis changed, and repair or rollback_patch.",
        "feedback": ctx.run.feedback, "active_patch_hash": ctx.run.active_patch_hash,
        "best_patch_hash": ctx.run.best_patch_hash or "baseline",
        "attempts_remaining": ctx.run.request.budget.max_patch_attempts - ctx.run.patch_attempts,
    }, ensure_ascii=False)})
    return ctx.checkpoint("decide_action", "failure_reflected", {"attempt": ctx.run.patch_attempts, "feedback": ctx.run.feedback})
