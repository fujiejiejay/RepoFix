"""CLI entry and explicitly labeled deterministic demonstration."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .broker import broker_from_settings
from .config import Settings
from .domain.models import Action, TaskRequest
from .execution.docker import find_docker
from .models.provider import ScriptedProvider
from .services.tasks import TaskService

DEMO_CASES = {
    "pagination": ("Pagination is 1-based. Fix skipped items and preserve validation.", "offset = page * page_size", "offset = (page - 1) * page_size"),
    "discount": ("The discount function takes a percentage from 0 to 100 and returns the final price rounded to two decimals.", "return round(amount * percent, 2)", "return round(amount * (1 - percent / 100), 2)"),
    "slug": ("Normalize a slug by stripping whitespace, lowercasing, and collapsing runs of whitespace to one hyphen.", 'return value.replace(" ", "-")', 'return re.sub(r"\\s+", "-", value.strip().lower())'),
}


def demo_provider(case: str) -> ScriptedProvider:
    _, old, new = DEMO_CASES[case]
    return ScriptedProvider([Action(kind="list_files"), Action(kind="read_file", path="src/demo_shop/catalog.py"),
        Action(kind="run_tests"), Action(kind="replace_text", path="src/demo_shop/catalog.py", old=old, new=new),
        Action(kind="get_diff"), Action(kind="finish", reason="Submit fixture patch to independent verification")])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor")
    demo = sub.add_parser("demo")
    demo.add_argument("--case", choices=list(DEMO_CASES), default="pagination")
    demo.add_argument("--live", action="store_true")
    demo.add_argument("--backend", choices=["docker", "local"], default="docker")
    demo.add_argument("--allow-local", action="store_true")
    submit = sub.add_parser("submit")
    submit.add_argument("task", type=Path)
    run = sub.add_parser("run")
    run.add_argument("id", nargs="?")
    show = sub.add_parser("show")
    show.add_argument("id")
    args = parser.parse_args()
    settings = Settings.from_env()
    if args.data_dir:
        settings.data_dir = args.data_dir.resolve()
    if args.command == "doctor":
        broker = broker_from_settings(settings)
        try:
            print(json.dumps({"python": sys.version.split()[0], "docker_cli": find_docker(),
                "backend": settings.backend, "local_opt_in": settings.allow_local,
                "repositories_exist": settings.repositories_file.is_file(), "live_model_configured": bool(settings.model and settings.api_key),
                "redis": broker.status()}, indent=2))
        finally:
            broker.close()
        return
    if args.command == "demo":
        settings.backend, settings.allow_local = args.backend, args.allow_local
        service = TaskService(settings, None if args.live else demo_provider(args.case))
        mode = "LIVE MODEL" if args.live else "SCRIPTED FIXTURE — engine verification only, not model accuracy"
        print(mode)
        task_id = service.create(TaskRequest(repository=f"demo-{args.case}", issue=DEMO_CASES[args.case][0]))
        service.process_one(task_id)
        task = service.store.get(task_id)
        print(task.report)
        print(f"Artifacts: {settings.data_dir / 'runs' / task_id / 'artifacts'}")
        service.close()
        if task.status != "verified":
            raise SystemExit(1)
        return
    service = TaskService(settings)
    if args.command == "submit":
        print(service.create(TaskRequest.model_validate_json(args.task.read_text(encoding="utf-8-sig"))))
    elif args.command == "run":
        print(service.process_one(args.id) or "No eligible queued task")
    elif args.command == "show":
        task = service.store.get(args.id)
        print(task.report or json.dumps({"id": task.id, "status": task.status, "next_node": task.next_node}, indent=2))
    service.close()


if __name__ == "__main__":
    main()
