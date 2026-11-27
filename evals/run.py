"""Run bundled tasks. Scripted mode tests the engine, live mode measures the configured model."""
import argparse
import json
from pathlib import Path

from repofix.cli import DEMO_CASES, demo_provider
from repofix.config import Settings
from repofix.domain.models import TaskRequest
from repofix.services.tasks import TaskService


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--backend", choices=["docker", "local"], default="docker")
    parser.add_argument("--allow-local", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("eval-results/report.json"))
    args = parser.parse_args()
    settings = Settings.from_env()
    settings.backend, settings.allow_local = args.backend, args.allow_local
    rows = []
    for case, (issue, _, _) in DEMO_CASES.items():
        service = TaskService(settings, None if args.live else demo_provider(case))
        run_id = service.create(TaskRequest(repository=f"demo-{case}", issue=issue))
        service.process_one(run_id)
        run = service.store.get(run_id)
        rows.append({"case": case, "id": run_id, "status": run.status, "steps": run.steps, "seconds": run.active_seconds, "tokens": run.input_tokens + run.output_tokens, "cost": run.cost})
        service.close()
    result = {"mode": "live" if args.live else "scripted_fixture", "model": settings.model if args.live else None,
              "scope": "Three bundled in-distribution synthetic tasks, not a generalization benchmark", "tasks": rows,
              "verified": sum(row["status"] == "verified" for row in rows), "total": len(rows)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["verified"] != result["total"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
