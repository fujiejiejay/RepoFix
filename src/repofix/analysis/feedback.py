"""Compare only public checks; independent checks never select candidates or repair plans."""
from ..domain.models import Run, TestResult


def compare_visible(run: Run, result: TestResult) -> dict:
    baseline = run.baseline
    old_failed = set(baseline.failed if baseline else [])
    collection = run.diagnosis is not None and run.diagnosis.collection_error
    if collection:
        old_failed = set()
    old_passed = set(baseline.passed if baseline else [])
    passed, failed = set(result.passed), set(result.failed)
    checks = {name: {"exit_code": check.exit_code, "valid": check.report_valid,
                     "output_excerpt": check.output[:1800]} for name, check in run.verification.items()
              if name.startswith("check:")}
    return {"collection_resolved": bool(collection and result.report_valid and result.exit_code == 0),
            "resolved": sorted(old_failed & passed), "remaining": sorted(old_failed - passed),
            "regressions": sorted(old_passed - passed), "new_failures": sorted(failed - old_failed),
            "missing": sorted((old_failed | old_passed) - passed - failed - set(result.skipped)),
            "skipped": result.skipped, "exit_code": result.exit_code,
            "report_valid": result.report_valid, "timed_out": result.timed_out,
            "checks": checks,
            "failure_excerpt": result.output[:1500] + "\n[...bounded...]\n" + result.output[-4500:]}


def visible_score(feedback: dict) -> tuple:
    return (len(feedback.get("resolved", [])) + int(feedback.get("collection_resolved", False)) - len(feedback.get("regressions", [])),
            -len(feedback.get("new_failures", [])),
            -sum(value["exit_code"] != 0 for value in feedback.get("checks", {}).values()))
