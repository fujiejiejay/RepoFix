"""Overfit guard: show that public tests alone accept patches the hidden tests reject.

For ten representative cases we replace the defective body with a hard-coded answer
that satisfies the public assertion but violates the contract. The expected result is
public 10/10 passed and hidden 10/10 rejected — evidence that the hidden suite is not
a duplicate of the public one. No model quota is used.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from repofix.config import Settings
from repofix.execution.testing import TestRunner

from .core_cases import CASES, materialize

# case -> (file, defective text, hard-coded replacement that only satisfies the public assertion)
OVERFIT = {
    "clamp": ("helpers.py", "min(low, max(high, value))", "5"),
    "average": ("helpers.py", "sum(values) / (len(values) + 1)", "3.0"),
    "prefix": ("helpers.py", "value.startswith(prefix)", "True"),
    "stable_unique": ("helpers.py", "sorted(set(values))", "['b', 'a']"),
    "chunk": ("helpers.py", "range(0, len(values), size + 1)", "range(0, 6, 2)"),
    "flatten": ("helpers.py", "result.extend(item)", "result.extend([2, 3])"),
    "reverse_words": ("helpers.py", '" ".join(value.split())', '"c b a"'),
    "count_vowels": ("helpers.py", 'sum(1 for ch in value if ch in "aeiou")', "5"),
    "binary_search": ("helpers.py", "if values[mid] == target + 1:", "if values[mid] == 5:"),
    "fibonacci": ("helpers.py", "a, b = b, a", "a, b = 55, 0"),
}


def apply_overfit(repo, case) -> str:
    path, old, new = OVERFIT[case.name]
    target = Path(repo.path) / "src" / case.family / path
    text = target.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise ValueError(f"overfit patch matches {text.count(old)} times for {case.name}")
    target.write_text(text.replace(old, new, 1), encoding="utf-8", newline="")
    return new


def evaluate(repo, settings: Settings) -> tuple[bool, bool]:
    runner = TestRunner(settings)
    image = runner.image_id(repo)

    def active() -> bool:
        return True

    root = Path(repo.path)
    public = runner.run(root, repo.target_tests, repo, active, image=image)
    public_passed = public.report_valid and public.exit_code == 0
    hidden = runner.run(root, ["repofix_checks"], repo, active, image=image, hidden=True)
    hidden_passed = (hidden.report_valid and hidden.exit_code == 0 and not hidden.skipped
                     and not hidden.failed and len(hidden.passed) >= repo.hidden_min_cases)
    return public_passed, not hidden_passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["local", "docker"], default="local")
    parser.add_argument("--allow-local", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("eval-results/overfit-guard.json"))
    args = parser.parse_args()
    cases = [case for case in CASES if case.name in OVERFIT]

    rows = []
    with TemporaryDirectory(prefix="repofix-overfit-") as temporary:
        root = Path(temporary)
        for case in cases:
            parent = root / case.name
            parent.mkdir(parents=True, exist_ok=True)
            repo, _ = materialize(parent, case)
            settings = Settings.from_env()
            settings.data_dir = parent / "data"
            settings.backend, settings.allow_local = args.backend, args.allow_local
            patch = apply_overfit(repo, case)
            public_passed, hidden_rejected = evaluate(repo, settings)
            rows.append({"case": case.name, "family": case.family, "patch": patch,
                         "public_passed": public_passed, "hidden_rejected": hidden_rejected})
            print(f"{case.name:<16} public={'PASS' if public_passed else 'FAIL':<4} "
                  f"hidden={'REJECT' if hidden_rejected else 'ACCEPT'}", flush=True)

    summary = {"cases": len(rows),
               "public_passed": sum(row["public_passed"] for row in rows),
               "hidden_rejected": sum(row["hidden_rejected"] for row in rows),
               "guarded": sum(row["public_passed"] and row["hidden_rejected"] for row in rows)}
    report = {"mode": "overfit_guard", "backend": args.backend,
              "scope": "hard-coded public-answer patches; measures whether hidden tests reject shallow fixes",
              "summary": summary, "cases": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\npublic passed: {summary['public_passed']}/{summary['cases']} | "
          f"hidden rejected: {summary['hidden_rejected']}/{summary['cases']} | "
          f"guarded: {summary['guarded']}/{summary['cases']}")
    print(f"report: {args.output}")


if __name__ == "__main__":
    main()
