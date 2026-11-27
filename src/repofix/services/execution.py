"""Runtime context: durable state, budget checks, evidence and side-effect fencing."""
from __future__ import annotations

import time
import re
from pathlib import Path

from ..config import Settings
from ..domain.models import CheckSpec, Run
from ..execution.testing import TestRunner
from ..execution.workspace import Workspace
from ..persistence.store import Store


class Halt(RuntimeError):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


class Execution:
    def __init__(self, run: Run, owner: str, store: Store, settings: Settings, provider, broker=None):
        self.run, self.owner, self.store, self.settings, self.provider = run, owner, store, settings, provider
        self.broker = broker
        self.workspace = Workspace(settings.data_dir, run.id)
        self.runner = TestRunner(settings)
        self.started = time.monotonic()
        self.previous_seconds = run.active_seconds

    def active(self) -> bool:
        return self.store.active(self.run.id, self.owner)

    def check(self) -> None:
        if not self.active():
            raise Halt("cancelled", "Cancellation requested")
        self.run.active_seconds = self.previous_seconds + time.monotonic() - self.started
        budget = self.run.request.budget
        if self.run.active_seconds >= budget.max_seconds or self.run.input_tokens + self.run.output_tokens >= budget.max_tokens:
            raise Halt("budget_exhausted", "Time or token budget exhausted")

    def checkpoint(self, next_node: str, kind: str, detail: dict | None = None) -> dict:
        self.run.active_seconds = self.previous_seconds + time.monotonic() - self.started
        self.run.next_node = next_node
        self.store.save(self.run, self.owner, kind, detail)
        if self.broker is not None:
            self.broker.publish_event(self.run.id)
        return {"run_id": self.run.id, "next_node": next_node}

    def artifact(self, name: str, content: str) -> None:
        if Path(name).name != name or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,180}", name):
            raise ValueError("Invalid artifact name")
        folder = self.workspace.root / "artifacts"
        folder.mkdir(exist_ok=True)
        (folder / name).write_text(content, encoding="utf-8", newline="")

    def test(self, root: Path, selectors: list[str], hidden: bool = False):
        self.check()
        remaining = self.run.request.budget.max_seconds - self.run.active_seconds
        def running():
            return self.active() and self.previous_seconds + time.monotonic() - self.started < self.run.request.budget.max_seconds
        return self.runner.run(root, selectors, self.run.repository, running, image=self.run.image_id or self.run.repository.image, hidden=hidden, timeout=max(0.1, min(self.settings.test_timeout, remaining)))

    def check_source(self, root: Path, spec: CheckSpec):
        self.check()
        remaining = self.run.request.budget.max_seconds - self.run.active_seconds
        def running():
            return self.active() and self.previous_seconds + time.monotonic() - self.started < self.run.request.budget.max_seconds
        return self.runner.run_check(root, spec, running, image=self.run.image_id or self.run.repository.image,
                                     timeout=max(0.1, min(self.settings.test_timeout, remaining)))
