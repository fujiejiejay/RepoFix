"""Reproducible engine acceptance; explicit scripted/live separation."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from repofix.config import Settings
from repofix.domain.models import TaskRequest
from repofix.services.tasks import TaskService

from .core_cases import CASES, materialize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["local", "docker"], default="docker")
    parser.add_argument("--allow-local", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("eval-results/core.json"))
    args = parser.parse_args()
    rows = []
    with TemporaryDirectory(prefix="repofix-core-") as temporary:
        root = Path(temporary)
        for case in CASES:
            repo, provider = materialize(root, case)
            config = root / f"{case.name}.json"
            config.write_text(json.dumps({case.name: repo.model_dump()}), encoding="utf-8")
            settings = Settings.from_env()
            settings.data_dir = root / "data"
            settings.repositories_file = config
            settings.backend, settings.allow_local = args.backend, args.allow_local
            service = TaskService(settings, None if args.live else provider)
            run_id = service.create(TaskRequest(repository=case.name, issue=case.issue))
            service.process_one(run_id)
            run = service.store.get(run_id)
            rows.append({"case": case.name, "family": case.family, "status": run.status, "error": run.error,
                         "error_type": run.diagnosis.error_type if run.diagnosis else None,
                         "steps": run.steps, "attempts": run.patch_attempts, "seconds": run.active_seconds,
                         "input_tokens": run.input_tokens, "output_tokens": run.output_tokens,
                         "independent_passed": len(run.verification.get("independent").passed) if "independent" in run.verification else 0})
            service.close()
            print(f"{case.name}: {run.status}", flush=True)
    report = {"mode": "live" if args.live else "scripted_fixture", "backend": args.backend,
              "scope": f"{len(CASES)} synthetic injected faults in {len({case.family for case in CASES})} small "
                       "fixture repository families; no real-project or model-quality claim in scripted mode",
              "verified": sum(row["status"] == "verified" for row in rows), "total": len(rows), "tasks": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if report["verified"] != report["total"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
