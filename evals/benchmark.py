"""Repeatable benchmark over the injected-fault suite; scripted and live stay separate."""
from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from repofix.config import Settings
from repofix.domain.models import TaskRequest
from repofix.services.tasks import TaskService

from .core_cases import CASES, materialize


def percentile(values: list[float], quantile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(quantile * len(ordered)) - 1))
    return ordered[index]


def wilson(success: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson interval; small samples deserve an interval, not a bare percentage."""
    if total == 0:
        return 0.0, 0.0
    rate = success / total
    denominator = 1 + z * z / total
    centre = (rate + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, centre - margin), min(1.0, centre + margin)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["local", "docker"], default="docker")
    parser.add_argument("--allow-local", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--case", action="append", default=[], help="limit to these case names")
    parser.add_argument("--output", type=Path, default=Path("eval-results/benchmark.json"))
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")
    cases = [case for case in CASES if not args.case or case.name in args.case]
    if not cases:
        parser.error("no matching cases")

    rows, model = [], "scripted"
    with TemporaryDirectory(prefix="repofix-bench-") as temporary:
        root = Path(temporary)
        for repeat in range(1, args.repeats + 1):
            for case in cases:
                parent = root / f"repeat-{repeat}"
                parent.mkdir(parents=True, exist_ok=True)
                repo, provider = materialize(parent, case)
                config = parent / f"{case.name}.json"
                config.write_text(json.dumps({case.name: repo.model_dump()}), encoding="utf-8")
                settings = Settings.from_env()
                settings.data_dir = parent / f"{case.name}-data"
                settings.repositories_file = config
                settings.backend, settings.allow_local = args.backend, args.allow_local
                model = settings.model if args.live else "scripted"
                service = TaskService(settings, None if args.live else provider)
                started = time.perf_counter()
                try:
                    run_id = service.create(TaskRequest(repository=case.name, issue=case.issue))
                    service.process_one(run_id)
                    run = service.store.get(run_id)
                    row = {"case": case.name, "family": case.family, "repeat": repeat, "status": run.status,
                           "error": run.error, "steps": run.steps, "attempts": run.patch_attempts,
                           "active_seconds": round(run.active_seconds, 2),
                           "wall_seconds": round(time.perf_counter() - started, 2),
                           "input_tokens": run.input_tokens, "output_tokens": run.output_tokens,
                           "cost": run.cost,
                           "independent_passed": len(run.verification["independent"].passed)
                           if "independent" in run.verification else 0}
                except Exception as error:  # a benchmark row must survive one broken task
                    row = {"case": case.name, "family": case.family, "repeat": repeat, "status": "benchmark_error",
                           "error": f"{type(error).__name__}: {error}", "steps": 0, "attempts": 0,
                           "active_seconds": 0.0, "wall_seconds": round(time.perf_counter() - started, 2),
                           "input_tokens": 0, "output_tokens": 0, "cost": 0.0, "independent_passed": 0}
                finally:
                    service.close()
                rows.append(row)
                print(f"[{repeat}/{args.repeats}] {case.name}: {row['status']} "
                      f"steps={row['steps']} wall={row['wall_seconds']}s", flush=True)

    verified = sum(row["status"] == "verified" for row in rows)
    by_case: dict[str, list[dict]] = {}
    for row in rows:
        by_case.setdefault(row["case"], []).append(row)
    summary = {
        "runs": len(rows), "verified": verified, "verified_rate": round(verified / len(rows), 4),
        "ci95": [round(value, 4) for value in wilson(verified, len(rows))],
        "cases": len(cases), "families": len({case.family for case in cases}),
        "cases_any_verified": sum(any(row["status"] == "verified" for row in items)
                                  for items in by_case.values()),
        "median_seconds": round(statistics.median([row["wall_seconds"] for row in rows]), 2),
        "p95_seconds": round(percentile([row["wall_seconds"] for row in rows], 0.95), 2),
        "mean_steps": round(statistics.fmean([row["steps"] for row in rows]), 2),
        "mean_input_tokens": round(statistics.fmean([row["input_tokens"] for row in rows]), 1),
        "mean_output_tokens": round(statistics.fmean([row["output_tokens"] for row in rows]), 1),
        "total_cost": round(sum(row["cost"] for row in rows), 6),
        "failures": dict(Counter(row["status"] for row in rows if row["status"] != "verified")),
    }
    report = {"mode": "live" if args.live else "scripted_fixture", "model": model, "backend": args.backend,
              "repeats": args.repeats, "started_at": datetime.now(timezone.utc).isoformat(),
              "scope": f"{len(cases)} synthetic injected faults in {len({case.family for case in cases})} small "
                       "fixture families; scripted mode measures the engine, live mode measures the configured "
                       "model; not a real-repository benchmark",
              "summary": summary, "tasks": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n{'case':<18}{'runs':>6}{'verified':>10}{'median_s':>10}{'mean_steps':>12}")
    for name, items in by_case.items():
        ok = sum(row["status"] == "verified" for row in items)
        print(f"{name:<18}{len(items):>6}{ok:>10}"
              f"{statistics.median([row['wall_seconds'] for row in items]):>10.1f}"
              f"{statistics.fmean([row['steps'] for row in items]):>12.1f}")
    rate = summary["verified_rate"] * 100
    low, high = summary["ci95"]
    print(f"\ntotal {verified}/{len(rows)} verified ({rate:.0f}%, 95% CI {low*100:.0f}-{high*100:.0f}%), "
          f"median {summary['median_seconds']}s, p95 {summary['p95_seconds']}s, "
          f"mean steps {summary['mean_steps']}")
    if summary["failures"]:
        print("failures:", summary["failures"])
    print(f"report: {args.output}")


if __name__ == "__main__":
    main()
