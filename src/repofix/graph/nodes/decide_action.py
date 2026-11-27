"""Ask for one typed action and reserve bounded work before executing it."""
import json

from langgraph.runtime import Runtime

from ...analysis.context import compact_messages
from ...domain.models import ProviderAttempt, now
from ...models.provider import ProviderPaused, estimate_tokens
from ...services.execution import Execution, Halt
from ..state import GraphState


def decide_action(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    run = ctx.run
    if run.steps >= run.request.budget.max_steps:
        raise Halt("budget_exhausted", "Tool step budget exhausted")
    if len(json.dumps(run.messages, ensure_ascii=False)) > 32000:
        ctx.artifact(f"messages-before-{run.steps}.json", json.dumps(run.messages, ensure_ascii=False))
    if ctx.settings.compact:
        compact_messages(run)
    # Reserve the tool schema and one maximum-size completion in the same request.
    estimated_request = estimate_tokens(json.dumps(run.messages, ensure_ascii=False)) + 3500 + ctx.settings.max_output_tokens
    if run.input_tokens + run.output_tokens + estimated_request > run.request.budget.max_tokens:
        raise Halt("budget_exhausted", "Insufficient remaining token budget for another model request")
    if run.next_retry_at and now() < run.next_retry_at:
        raise ProviderPaused("Provider cooldown has not elapsed", run.provider_error or "provider",
                             retry_after=run.next_retry_at - now())
    try:
        decision = ctx.provider.decide(run.messages)
    except ProviderPaused as error:
        record_usage(ctx, [error.attempt])
        run.provider_error = error.category
        ctx.check()
        if error.category == "protocol":
            run.protocol_retries += 1
            if run.protocol_retries <= 2:
                run.messages.append({"role": "user", "content": str(error) + ". Do not repeat any previously completed action."})
                return ctx.checkpoint("decide_action", "protocol_correction", {"retry": run.protocol_retries})
        if error.category in {"rate_limit", "unavailable", "transport"}:
            run.provider_retries += 1
            run.next_retry_at = now() + max(error.retry_after, min(60, 5 * 2 ** min(run.provider_retries - 1, 5)))
        raise
    run.steps += 1
    record_usage(ctx, decision.attempts or [ProviderAttempt(category="success", input_tokens=decision.input_tokens,
                                                          output_tokens=decision.output_tokens, estimated=decision.estimated)])
    run.protocol_retries, run.provider_retries = 0, 0
    run.provider_error, run.next_retry_at = None, None
    ctx.check()
    run.pending_action = decision.action
    call_id = decision.call_id or f"action_{run.steps}"
    run.pending_call_id = call_id
    run.messages.append({"role": "assistant", "content": None, "tool_calls": [{"id": call_id, "type": "function", "function": {"name": "perform_action", "arguments": decision.action.model_dump_json()}}]})
    return ctx.checkpoint("execute_action", "action_selected", {"step": run.steps, "action": decision.action.kind, "reason": decision.action.reason, "input_tokens": decision.input_tokens, "output_tokens": decision.output_tokens})


def record_usage(ctx: Execution, attempts: list[ProviderAttempt]) -> None:
    run = ctx.run
    run.provider_attempts.extend(attempts)
    run.input_tokens += sum(item.input_tokens for item in attempts)
    run.output_tokens += sum(item.output_tokens for item in attempts)
    run.estimated_usage |= any(item.estimated or item.usage_unknown for item in attempts)
    run.cost = (run.input_tokens * ctx.settings.input_price + run.output_tokens * ctx.settings.output_price) / 1_000_000
