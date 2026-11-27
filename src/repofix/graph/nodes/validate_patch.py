"""Enforce the immutable baseline and source edit policy before independent execution."""
from langgraph.runtime import Runtime

from ...domain.models import PatchAttempt
from ...execution.workspace import digest
from ...services.execution import Execution, Halt
from ..state import GraphState


def validate_patch(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    changes, diff = ctx.workspace.changes(ctx.run.repository)
    if not changes:
        raise Halt("verification_failed", "No source patch submitted")
    if ctx.run.patch_attempts >= ctx.run.request.budget.max_patch_attempts:
        raise Halt("budget_exhausted", "Candidate patch budget exhausted")
    patch_hash = digest("\n".join(change.model_dump_json() for change in changes).encode())
    if any(item.patch_hash == patch_hash for item in ctx.run.attempts):
        raise Halt("verification_failed", "Repeated candidate patch without progress; inspect prior visible feedback")
    ctx.run.patch_attempts += 1
    ctx.run.attempts.append(PatchAttempt(number=ctx.run.patch_attempts, parent_hash=ctx.run.active_patch_hash,
                                       patch_hash=patch_hash, plan_version=ctx.run.plans[-1].version if ctx.run.plans else 0,
                                       changes=changes, diff=diff))
    ctx.run.active_patch_hash = patch_hash
    ctx.run.changes, ctx.run.diff = changes, diff
    ctx.artifact("candidate.patch", diff)
    ctx.artifact(f"candidate-{ctx.run.patch_attempts}.patch", diff)
    return ctx.checkpoint("verify_patch", "patch_validated", {"attempt": ctx.run.patch_attempts, "files": [change.path for change in changes]})
