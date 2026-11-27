"""Create an evidence-based report; the model cannot declare verification success."""
from langgraph.runtime import Runtime

from ...services.execution import Execution
from ..state import GraphState


def write_report(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    run = ctx.run
    status = run.report
    lines = [f"# RepoFix {run.id}", f"Status: {status}", f"Repository: {run.request.repository}", f"Revision: {run.revision}",
             f"Environment: {run.image_id}", f"Tool steps: {run.steps}; patch attempts: {run.patch_attempts}",
             f"Input/output tokens: {run.input_tokens}/{run.output_tokens}; estimated usage: {run.estimated_usage}",
             f"Estimated model cost: {run.cost:.6f} (configured currency/rates)",
             f"Provider attempts: {len(run.provider_attempts)}; unknown usage: {sum(item.usage_unknown for item in run.provider_attempts)}",
             "", "## Diagnosis"]
    if run.diagnosis:
        lines.append(run.diagnosis.summary)
        lines.extend(f"- {item}" for item in run.diagnosis.evidence)
    lines.append("\n## Repair plans")
    for plan in run.plans:
        lines.extend([f"### Version {plan.version} ({plan.source})", plan.hypothesis,
                      f"Files: {', '.join(plan.target_files)}", f"Uncertainty: {plan.uncertainty}"])
        lines.extend(f"- {step}" for step in plan.steps)
    lines.append("\n## Candidate history (visible checks only)")
    for attempt in run.attempts:
        lines.append(f"- #{attempt.number} {attempt.patch_hash[:12]} parent={attempt.parent_hash[:12]} plan={attempt.plan_version}: "
                     f"resolved={len(attempt.feedback.get('resolved', []))}; regressions={len(attempt.feedback.get('regressions', []))}; "
                     f"remaining={len(attempt.feedback.get('remaining', []))}")
    lines.append("\n## Verification")
    for name, result in run.verification.items():
        lines.append(f"- {name}: exit={result.exit_code}; passed={len(result.passed)}; failed={len(result.failed)}; skipped={len(result.skipped)}")
    if run.error:
        lines.append(f"\nLimitation: {run.error}")
    lines.extend(["", "## Candidate patch", "```diff", run.diff, "```", "", "Tests establish the configured contract, not a proof of general correctness. Human review is required."])
    run.report = "\n".join(lines)
    ctx.artifact("report.md", run.report)
    run.status = status
    return ctx.checkpoint("end", "run_finished", {"status": status})
