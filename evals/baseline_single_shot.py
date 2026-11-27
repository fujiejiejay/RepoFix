"""Single-shot LLM repair baseline: one model call, one patch, no verification loop.

Compares against the agent's multi-step verified rate to isolate the value of the
search/verify/rollback loop. ``--oracle`` substitutes the ground-truth patch for the
model so the acceptance path can be validated without spending quota.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from repofix.config import Settings
from repofix.execution.testing import TestRunner

from .benchmark import percentile, wilson
from .core_cases import CASES, materialize

SINGLE_SHOT_SYSTEM = (
    "You fix a bug in a small Python repository. Given an issue, a failing test and the "
    "source files, return ONLY a JSON object of the form "
    "{\"edits\": [{\"path\": \"<repo-relative path>\", \"old\": \"<exact text>\", \"new\": \"<replacement>\"}]}. "
    "Each \"old\" must match exactly once in its file. Make a minimal, general fix. "
    "Do not modify tests. Return valid JSON only, with no prose or code fences."
)


def collect_sources(repo) -> dict[str, str]:
    root = Path(repo.path)
    result = {}
    for path in sorted((root / "src").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        result[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
    return result


def build_prompt(case, repo, sources: dict[str, str]) -> str:
    tests = (Path(repo.path) / "tests" / "test_target.py").read_text(encoding="utf-8")
    parts = [f"Issue: {case.issue}", "", "Failing test (tests/test_target.py):", "```python", tests, "```", "",
             "Source files:"]
    for path, content in sources.items():
        parts += [f"### {path}", "```python", content, "```", ""]
    return "\n".join(parts)


def call_model(settings: Settings, prompt: str) -> tuple[str, int, int]:
    body = {"model": settings.model,
            "messages": [{"role": "system", "content": SINGLE_SHOT_SYSTEM},
                         {"role": "user", "content": prompt}],
            "max_tokens": settings.max_output_tokens}
    with httpx.Client(trust_env=False) as client:
        response = client.post(settings.base_url.rstrip("/") + "/chat/completions",
                               headers={"Authorization": f"Bearer {settings.api_key}"}, json=body, timeout=120)
    if response.status_code != 200:
        raise RuntimeError(f"model HTTP {response.status_code}: {response.text[:300]}")
    payload = response.json()
    usage = payload.get("usage") or {}
    content = payload["choices"][0]["message"].get("content") or ""
    return content, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))


def parse_edits(content: str) -> list[dict]:
    start, end = content.find("{"), content.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in model output")
    payload = json.loads(content[start:end + 1])
    edits = payload.get("edits")
    if not isinstance(edits, list) or not edits:
        raise ValueError("edits missing or empty")
    return edits


def apply_edits(repo, edits: list[dict]) -> None:
    root = Path(repo.path)
    for edit in edits:
        path = str(edit.get("path", ""))
        old, new = str(edit.get("old", "")), str(edit.get("new", ""))
        if not any(path == allowed or path.startswith(allowed.rstrip("/") + "/") for allowed in repo.allowed_paths):
            raise ValueError(f"path outside allowed paths: {path}")
        target = root / path
        if not target.is_file():
            raise ValueError(f"missing file: {path}")
        text = target.read_text(encoding="utf-8")
        if text.count(old) != 1:
            raise ValueError(f"old text matches {text.count(old)} times in {path}")
        target.write_text(text.replace(old, new, 1), encoding="utf-8", newline="")


def baseline_of(repo, settings: Settings):
    runner = TestRunner(settings)
    image = runner.image_id(repo)

    def active() -> bool:
        return True

    return runner.run(Path(repo.path), repo.target_tests, repo, active, image=image)


def assess(repo, settings: Settings, baseline) -> tuple[str, dict]:
    runner = TestRunner(settings)
    image = runner.image_id(repo)

    def active() -> bool:
        return True

    root = Path(repo.path)
    results = {"baseline": baseline}
    if baseline.exit_code == 0:
        return "not_reproduced", results
    target = runner.run(root, repo.target_tests, repo, active, image=image)
    results["target"] = target
    if repo.regression_tests:
        results["regression"] = runner.run(root, repo.regression_tests, repo, active, image=image)
    checks_ok = True
    for spec in repo.checks:
        check = runner.run_check(root, spec, active, image=image)
        results[f"check:{spec.kind}"] = check
        checks_ok = checks_ok and check.report_valid and check.exit_code == 0 and not check.timed_out and not check.cancelled
    collection = baseline.exit_code == 2
    required = set(baseline.passed + ([] if collection else baseline.failed))
    target_ok = (target.report_valid and target.exit_code == 0 and not target.timed_out and not target.cancelled
                 and required <= set(target.passed))
    regression_ok = True
    if "regression" in results:
        regression = results["regression"]
        regression_ok = (regression.report_valid and regression.exit_code == 0
                         and not regression.timed_out and not regression.cancelled)
    visible_ok = target_ok and regression_ok and checks_ok
    if not (visible_ok and repo.hidden_tests):
        return "verification_failed", results
    hidden = runner.run(root, ["repofix_checks"], repo, active, image=image, hidden=True)
    results["independent"] = hidden
    accepted = (hidden.report_valid and hidden.exit_code == 0 and not hidden.skipped
                and not hidden.timed_out and not hidden.cancelled and len(hidden.passed) >= repo.hidden_min_cases)
    return ("verified" if accepted else "verification_failed"), results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["local", "docker"], default="docker")
    parser.add_argument("--allow-local", action="store_true")
    parser.add_argument("--case", action="append", default=[], help="limit to these case names")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--oracle", action="store_true", help="use ground-truth patch instead of the model")
    parser.add_argument("--output", type=Path, default=Path("eval-results/single-shot.json"))
    args = parser.parse_args()
    cases = [case for case in CASES if not args.case or case.name in args.case]
    if not cases:
        parser.error("no matching cases")

    rows = []
    with TemporaryDirectory(prefix="repofix-single-") as temporary:
        root = Path(temporary)
        for repeat in range(1, args.repeats + 1):
            for case in cases:
                parent = root / f"repeat-{repeat}"
                parent.mkdir(parents=True, exist_ok=True)
                repo, _ = materialize(parent, case)
                settings = Settings.from_env()
                settings.data_dir = parent / f"{case.name}-data"
                settings.backend, settings.allow_local = args.backend, args.allow_local
                started = time.perf_counter()
                edits, input_tokens, output_tokens, status, error = [], 0, 0, "error", None
                try:
                    baseline = baseline_of(repo, settings)
                    if baseline.exit_code == 0:
                        status = "not_reproduced"
                    else:
                        if args.oracle:
                            edits = [{"path": f"src/{case.family}/{path}", "old": bad, "new": good}
                                     for path, good, bad in case.edits]
                        else:
                            prompt = build_prompt(case, repo, collect_sources(repo))
                            content, input_tokens, output_tokens = call_model(settings, prompt)
                            edits = parse_edits(content)
                        apply_edits(repo, edits)
                        status, _ = assess(repo, settings, baseline)
                except Exception as caught:  # a benchmark row must survive one broken task
                    status, error = "error", f"{type(caught).__name__}: {caught}"
                rows.append({"case": case.name, "family": case.family, "repeat": repeat, "status": status,
                             "error": error, "edits": len(edits), "input_tokens": input_tokens,
                             "output_tokens": output_tokens, "wall_seconds": round(time.perf_counter() - started, 2)})
                print(f"[{repeat}/{args.repeats}] {case.name}: {status} edits={len(edits)} "
                      f"tokens={input_tokens + output_tokens} wall={rows[-1]['wall_seconds']}s", flush=True)

    verified = sum(row["status"] == "verified" for row in rows)
    total_tokens = [row["input_tokens"] + row["output_tokens"] for row in rows]
    by_case = {}
    for row in rows:
        by_case.setdefault(row["case"], []).append(row["status"])
    summary = {"runs": len(rows), "verified": verified, "verified_rate": round(verified / len(rows), 4),
               "ci95": [round(value, 4) for value in wilson(verified, len(rows))],
               "cases": len(cases), "cases_any_verified": sum(any(status == "verified" for status in statuses)
                                                               for statuses in by_case.values()),
               "median_tokens": round(statistics.median(total_tokens), 1),
               "median_seconds": round(statistics.median([row["wall_seconds"] for row in rows]), 2),
               "p95_seconds": round(percentile([row["wall_seconds"] for row in rows], 0.95), 2),
               "failures": {status: sum(row["status"] == status for row in rows) for status in
                            sorted({row["status"] for row in rows if row["status"] != "verified"})}}
    report = {"mode": "oracle" if args.oracle else "live_single_shot", "model": settings.model if not args.oracle else None,
              "backend": args.backend, "repeats": args.repeats, "scope":
              "single-shot LLM repair (one call, no verification loop) over the injected-fault suite; "
              "compared against the agent under identical acceptance criteria", "summary": summary, "tasks": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    low, high = summary["ci95"]
    print(f"\nsingle-shot: {verified}/{len(rows)} verified ({summary['verified_rate'] * 100:.0f}%, "
          f"95% CI {low * 100:.0f}-{high * 100:.0f}%), median tokens {summary['median_tokens']}, "
          f"median {summary['median_seconds']}s")
    print(f"report: {args.output}")


if __name__ == "__main__":
    main()
