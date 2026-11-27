"""Dispatch one tool. Idempotent edits allow at-least-once node recovery."""
from langgraph.runtime import Runtime

from ...execution.workspace import PolicyError
from ...services.execution import Execution
from ...tools.repository import observation_text, perform
from ..state import GraphState


def execute_action(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    action = ctx.run.pending_action
    if action is None:
        raise PolicyError("No pending action")
    if action.kind == "finish":
        result, next_node = {"status": "submitted_for_independent_verification"}, "validate_patch"
    else:
        try:
            result = perform(ctx, action)
        except (PolicyError, OSError, SyntaxError, UnicodeError) as error:
            result = {"error": str(error)[:1500], "type": type(error).__name__}
        next_node = "decide_action"
    ctx.check()
    ctx.run.messages.append({"role": "tool", "tool_call_id": ctx.run.pending_call_id or f"action_{ctx.run.steps}", "content": observation_text(result)})
    ctx.run.pending_action = None
    ctx.run.pending_call_id = None
    return ctx.checkpoint(next_node, "tool_finished", {"step": ctx.run.steps, "action": action.kind, "error": result.get("error")})
