"""Rebuild a clean workspace, replay only approved source changes, and run trusted tests."""
from langgraph.runtime import Runtime

from ...domain.models import TestResult
from ...execution.workspace import PolicyError
from ...services.execution import Execution, Halt
from ..state import GraphState


def visible_passed(ctx: Execution) -> bool:
    result = ctx.run.verification.get("visible")
    baseline = ctx.run.baseline
    if result is None or baseline is None:
        return False
    # JUnit collection errors name a module, not a test case that can later "pass".
    collection = ctx.run.diagnosis is not None and ctx.run.diagnosis.collection_error
    required = set(baseline.passed + ([] if collection else baseline.failed))
    checks_passed = all(check.report_valid and check.exit_code == 0 and not check.timed_out and not check.cancelled
                        for name, check in ctx.run.verification.items() if name.startswith("check:"))
    checks_complete = all(f"check:{spec.kind}" in ctx.run.verification for spec in ctx.run.repository.checks)
    # Platform-specific skips are recorded, but every baseline identity must still show up as passed.
    return bool(result.report_valid and result.exit_code == 0 and not result.timed_out and not result.cancelled
                and result.passed and required <= set(result.passed) and checks_passed and checks_complete)


def verify_patch(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    repo = ctx.run.repository
    root = ctx.workspace.replay(ctx.run.changes, repo, ctx.run.patch_attempts)
    target = ctx.test(root, repo.target_tests)
    results = [target]
    ctx.run.verification = {"target": target}
    if target.report_valid and target.exit_code == 0 and repo.regression_tests:
        regression = ctx.test(root, repo.regression_tests)
        ctx.run.verification["regression"] = regression
        results.append(regression)
    ctx.run.verification["visible"] = merge_results(results)
    if all(result.report_valid and result.exit_code == 0 for result in results):
        for spec in repo.checks:
            try:
                ctx.run.verification[f"check:{spec.kind}"] = ctx.check_source(root, spec)
            except PolicyError as error:
                raise Halt("environment_blocked", f"Configured checker cannot run: {error}") from error
    if visible_passed(ctx):
        ctx.run.verification["independent"] = ctx.test(root, ["repofix_checks"], hidden=True)
    for key, value in ctx.run.verification.items():
        ctx.artifact(f"verify-{ctx.run.patch_attempts}-{key.replace(':', '-')}.json", value.model_dump_json(indent=2))
    ctx.check()
    return ctx.checkpoint("review_verification", "verification_completed", {key: {"passed": len(value.passed), "failed": len(value.failed), "exit_code": value.exit_code} for key, value in ctx.run.verification.items()})


def merge_results(results: list[TestResult]) -> TestResult:
    return TestResult(exit_code=next((result.exit_code for result in results if result.exit_code != 0), 0),
                      passed=sorted({name for result in results for name in result.passed}),
                      failed=sorted({name for result in results for name in result.failed}),
                      skipped=sorted({name for result in results for name in result.skipped}),
                      output="\n".join(result.output for result in results), seconds=sum(result.seconds for result in results),
                      timed_out=any(result.timed_out for result in results), cancelled=any(result.cancelled for result in results),
                      report_valid=all(result.report_valid for result in results))
