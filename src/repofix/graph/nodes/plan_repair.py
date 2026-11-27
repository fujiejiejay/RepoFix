"""Seed an explicitly provisional plan; the same agent can replace it using update_plan."""
from langgraph.runtime import Runtime

from ...domain.models import RepairPlan
from ...services.execution import Execution
from ..state import GraphState


def plan_repair(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    run = ctx.run
    if not run.plans:
        diagnosis = run.diagnosis
        run.plans.append(RepairPlan(
            hypothesis=diagnosis.summary if diagnosis else "Investigate the reproduced failure before modifying source",
            evidence=diagnosis.evidence[:12] if diagnosis else [],
            target_files=[item["path"] for item in run.context_refs[:8]],
            steps=["Inspect failing tests and cited source", "Confirm root cause with update_plan", "Apply minimal general source correction"],
            validation=[*run.repository.target_tests, *run.repository.regression_tests, *[check.kind for check in run.repository.checks]],
        ))
    ctx.artifact(f"plan-{run.plans[-1].version}.json", run.plans[-1].model_dump_json(indent=2))
    return ctx.checkpoint("collect_context", "repair_plan_prepared", {"plan_version": run.plans[-1].version})
