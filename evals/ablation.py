"""Ablation: how retrieval and message compaction trade token cost against success rate.

Runs the same tasks under three configurations — full, no_compact, no_retrieve — and
reports median total tokens and verified rate per configuration. Scripted mode (no
--live) validates the plumbing without spending quota; token deltas are only meaningful
under --live.
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from tempfile import TemporaryDirectory

from repofix.config import Settings
from repofix.domain.models import TaskRequest
from repofix.services.tasks import TaskService

from .benchmark import wilson
from .core_cases import CASES, materialize

CONFIGS = [
    ("full", True, True),
    ("no_compact", False, True),
    ("no_retrieve", True, False),
]


def run_config(name: str, compact: bool, retrieve: bool, cases, args) -> list[dict]:
    rows = []
    with TemporaryDirectory(prefix=f"repofix-abl-{name}-") as temporary:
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
                settings.compact, settings.retrieve = compact, retrieve
                service = TaskService(settings, None if args.live else provider)
                try:
                    run_id = service.create(TaskRequest(repository=case.name, issue=case.issue))
                    service.process_one(run_id)
                    run = service.store.get(run_id)
                    rows.append({"config": name, "case": case.name, "family": case.family, "repeat": repeat,
                                 "status": run.status, "steps": run.steps, "input_tokens": run.input_tokens,
                                 "output_tokens": run.output_tokens, "wall_seconds": round(run.active_seconds, 2)})
                except Exception as caught:
                    rows.append({"config": name, "case": case.name, "family": case.family, "repeat": repeat,
                                 "status": "error", "error": f"{type(caught).__name__}: {caught}", "steps": 0,
                                 "input_tokens": 0, "output_tokens": 0, "wall_seconds": 0.0})
                finally:
                    service.close()
                print(f"[{name}] {repeat}/{args.repeats} {case.name}: {rows[-1]['status']}", flush=True)
    return rows


def summarize(name: str, rows: list[dict]) -> dict:
    verified = sum(row["status"] == "verified" for row in rows)
    tokens = [row["input_tokens"] + row["output_tokens"] for row in rows]
    return {"runs": len(rows), "verified": verified, "verified_rate": round(verified / len(rows), 4),
            "ci95": [round(value, 4) for value in wilson(verified, len(rows))],
            "median_tokens": round(statistics.median(tokens), 1),
            "mean_tokens": round(statistics.fmean(tokens), 1) if tokens else 0.0,
            "median_steps": round(statistics.median([row["steps"] for row in rows]), 1),
            "failures": {status: sum(row["status"] == status for row in rows) for status in
                         sorted({row["status"] for row in rows if row["status"] != "verified"})}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["local", "docker"], default="docker")
    parser.add_argument("--allow-local", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--case", action="append", default=[], help="limit to these case names")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--output", type=Path, default=Path("eval-results/ablation.json"))
    args = parser.parse_args()
    cases = [case for case in CASES if not args.case or case.name in args.case]
    if not cases:
        parser.error("no matching cases")

    rows = []
    for name, compact, retrieve in CONFIGS:
        rows.extend(run_config(name, compact, retrieve, cases, args))

    summary = {name: summarize(name, [row for row in rows if row["config"] == name]) for name, _, _ in CONFIGS}
    report = {"mode": "live" if args.live else "scripted_fixture", "model": Settings.from_env().model if args.live else None,
              "backend": args.backend, "repeats": args.repeats, "cases": len(cases),
              "scope": "retrieval/compaction ablation over the injected-fault suite; token deltas meaningful only under --live",
              "configs": summary, "tasks": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n{'config':<12}{'runs':>6}{'verified':>10}{'median_tok':>12}{'median_steps':>13}")
    for name, _, _ in CONFIGS:
        item = summary[name]
        print(f"{name:<12}{item['runs']:>6}{item['verified']:>10}{item['median_tokens']:>12.1f}{item['median_steps']:>13.1f}")
    if args.live and summary["full"]["median_tokens"]:
        saved = (summary["no_compact"]["median_tokens"] - summary["full"]["median_tokens"]) / summary["no_compact"]["median_tokens"] * 100
        print(f"\ncompaction token saving vs no_compact: {saved:.1f}%")
    print(f"report: {args.output}")


if __name__ == "__main__":
    main()
