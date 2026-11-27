"""Require a repeatable failing test, and establish previously passing test identities."""
from langgraph.runtime import Runtime

from ...analysis.diagnosis import analyze_failure
from ...execution.workspace import files
from ...services.execution import Execution, Halt
from ..state import GraphState


def reproduce_failure(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    repo = ctx.run.repository
    selectors = list(dict.fromkeys(repo.target_tests + repo.regression_tests))
    first = ctx.test(ctx.workspace.base, selectors)
    ctx.run.baseline = first
    ctx.run.diagnosis = analyze_failure(first, list(files(ctx.workspace.base)), ctx.run.request.failure_log)
    ctx.artifact("baseline-1.json", first.model_dump_json(indent=2))
    ctx.check()
    collection_code = (first.exit_code == 2 and ctx.run.diagnosis.collection_error
                       and ctx.run.diagnosis.category == "code")
    if (ctx.run.diagnosis.category in {"environment", "timeout"} or (first.exit_code == 2 and not collection_code)
            or (not first.report_valid and not collection_code) or first.exit_code not in {0, 1, 2} or first.timed_out):
        raise Halt("environment_blocked", "Baseline execution did not produce a valid pytest failure")
    if first.exit_code == 0 or (not first.failed and not collection_code):
        raise Halt("not_reproduced", "Configured tests do not fail on this baseline")
    second = ctx.test(ctx.workspace.base, selectors)
    ctx.artifact("baseline-2.json", second.model_dump_json(indent=2))
    ctx.check()
    second_diagnosis = analyze_failure(second, list(files(ctx.workspace.base)))
    stable = (second.exit_code == first.exit_code and set(first.failed) == set(second.failed)
              and set(first.passed) == set(second.passed)
              and (not collection_code or (second_diagnosis.error_type == ctx.run.diagnosis.error_type
                   and second_diagnosis.suspected_files == ctx.run.diagnosis.suspected_files)))
    ctx.run.diagnosis.stable = stable
    if not stable:
        raise Halt("not_reproduced", "Repeated baseline tests disagree; investigate flaky/environment behavior")
    ctx.run.baseline = first
    return ctx.checkpoint("analyze_failure", "failure_reproduced", {"failed": first.failed, "passed": len(first.passed)})
