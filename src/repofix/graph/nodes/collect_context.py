"""Seed the model with failure evidence and a repository map, excluding private tests."""
import json

from langgraph.runtime import Runtime

from ...models.provider import SYSTEM
from ...services.execution import Execution
from ..state import GraphState


def collect_context(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    if not ctx.run.messages:
        run = ctx.run
        content = {"issue": run.request.issue, "reported_log_excerpt": run.request.failure_log[:2000],
                   "diagnosis": run.diagnosis.model_dump() if run.diagnosis else None,
                   "context": run.context_summary,
                   "plan": run.plans[-1].model_dump() if run.plans else None,
                   "raw_log_artifact": "baseline-1.json",
                   "editable_source_paths": run.repository.allowed_paths,
                   "target_tests": run.repository.target_tests}
        run.messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": json.dumps(content, ensure_ascii=False)}]
    return ctx.checkpoint("decide_action", "context_prepared")
