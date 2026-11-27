"""Persist reproducible, cited diagnostics before asking the single model for actions."""
from langgraph.runtime import Runtime

from ...analysis.diagnosis import analyze_failure as diagnose
from ...execution.workspace import files
from ...services.execution import Execution
from ..state import GraphState


def analyze_failure(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    if ctx.run.baseline and ctx.run.diagnosis is None:
        ctx.run.diagnosis = diagnose(ctx.run.baseline, list(files(ctx.workspace.base)), ctx.run.request.failure_log)
    if ctx.run.diagnosis:
        ctx.artifact("diagnosis.json", ctx.run.diagnosis.model_dump_json(indent=2))
    return ctx.checkpoint("retrieve_context", "failure_analyzed", {"diagnosis": ctx.run.diagnosis.model_dump() if ctx.run.diagnosis else {}})
