"""Permit feedback on visible failures; final independent tests are not a tuning oracle."""
from langgraph.runtime import Runtime

from ...analysis.feedback import compare_visible, visible_score
from ...services.execution import Execution, Halt
from ..state import GraphState
from .verify_patch import visible_passed


def bounded_output(text: str, head: int = 2000, tail: int = 6000) -> str:
    """Keep checkpoints small; the complete log stays in the per-result artifact."""
    if len(text) <= head + tail + 120:
        return text
    return text[:head] + "\n[...persisted excerpt; full log in verification artifacts...]\n" + text[-tail:]


def review_verification(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    hidden = ctx.run.verification.get("independent")
    if any(not value.report_valid for name, value in ctx.run.verification.items() if name.startswith("check:")):
        raise Halt("environment_blocked", "Configured source checker did not execute validly; inspect its environment/configuration")
    visible = ctx.run.verification["visible"]
    ctx.run.feedback = compare_visible(ctx.run, visible)
    if ctx.run.attempts:
        attempt = ctx.run.attempts[-1]
        attempt.results = {name: value for name, value in ctx.run.verification.items() if name != "independent"}
        attempt.feedback = ctx.run.feedback
        prior = next((item for item in ctx.run.attempts[:-1] if item.patch_hash == ctx.run.best_patch_hash), None)
        old_score = visible_score(prior.feedback) if prior else (0, 0, 0)
        score = visible_score(attempt.feedback)
        if score > old_score or visible_passed(ctx):
            ctx.run.best_patch_hash, ctx.run.no_progress = attempt.patch_hash, 0
        else:
            ctx.run.no_progress += 1
        ctx.artifact(f"attempt-{attempt.number}.json", attempt.model_dump_json(indent=2))
    for result in ctx.run.verification.values():
        result.output = bounded_output(result.output)
    if visible_passed(ctx):
        accepted = hidden is not None and hidden.report_valid and hidden.exit_code == 0 and not hidden.skipped and not hidden.timed_out and not hidden.cancelled and len(hidden.passed) >= ctx.run.repository.hidden_min_cases
        ctx.run.status = "verified" if accepted else "verification_failed"
        ctx.run.error = None if accepted else "Independent checks failed or were incomplete; no hidden-test feedback loop"
    elif ctx.run.patch_attempts < ctx.run.request.budget.max_patch_attempts:
        return ctx.checkpoint("reflect_failure", "repair_requested", {"attempt": ctx.run.patch_attempts})
    else:
        ctx.run.status = "verification_failed"
        ctx.run.error = "Candidate attempts exhausted without passing visible regression checks"
    # Final status must only release the lease after the report is durably written.
    ctx.run.report = ctx.run.status
    ctx.run.status = "running"
    return ctx.checkpoint("write_report", "verification_decided", {"result": ctx.run.report})
