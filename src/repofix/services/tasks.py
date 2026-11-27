"""Task lifecycle and graph execution; a heartbeat fences stale workers."""
from __future__ import annotations

import threading
from uuid import uuid4

from ..broker import broker_from_settings
from ..config import Settings
from ..domain.models import Run, TaskRequest
from ..execution.workspace import PolicyError, require_hidden_tests, resolve_revision
from ..graph.build import build_graph
from ..models.provider import ChatProvider, Provider, ProviderPaused
from ..persistence.store import LeaseLost, Store
from .execution import Execution, Halt


class TaskService:
    def __init__(self, settings: Settings, provider: Provider | None = None):
        self.settings = settings
        self.store = Store(settings.database_url, settings.data_dir)
        self.provider = provider or ChatProvider(settings)
        self.broker = broker_from_settings(settings)

    def create(self, request: TaskRequest, delivery: str | None = None) -> str:
        repositories = self.settings.repositories()
        if request.repository not in repositories:
            raise PolicyError("Repository is not registered")
        repo = repositories[request.repository]
        require_hidden_tests(repo.hidden_tests)
        revision = resolve_revision(repo, request.revision)
        run_id = self.store.create(Run(request=request, repository=repo, revision=revision), delivery)
        self.broker.publish_task(run_id)
        return run_id

    def close(self) -> None:
        self.broker.close()
        self.store.engine.dispose()

    def process_one(self, run_id: str | None = None) -> str | None:
        owner = uuid4().hex
        run = self.store.claim(owner, self.settings.lease_seconds, run_id)
        if run is None:
            return None
        run.status, run.error = "running", None
        context = Execution(run, owner, self.store, self.settings, self.provider, self.broker)
        stopped = threading.Event()

        def heartbeat():
            while not stopped.wait(max(1, self.settings.lease_seconds / 4)):
                if not self.store.renew(run.id, owner, self.settings.lease_seconds):
                    return

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            context.checkpoint(run.next_node, "run_started")
            build_graph().invoke({"run_id": run.id, "next_node": run.next_node}, context=context, config={"recursion_limit": run.request.budget.max_steps * 3 + 30})
        except LeaseLost:
            pass
        except Exception as error:
            if isinstance(error, Halt):
                run.status, run.error = error.status, str(error)
            elif isinstance(error, ProviderPaused):
                run.status = ("paused_protocol" if error.category == "protocol" else
                              "paused_configuration" if error.category in {"authentication", "configuration"} else
                              "retry_wait" if error.category in {"rate_limit", "unavailable", "transport"} and run.provider_retries <= 3 else
                              "paused_provider")
                run.error = str(error)
            elif isinstance(error, PolicyError):
                run.status = "environment_blocked" if run.next_node in {"prepare_workspace", "reproduce_failure"} else "verification_failed"
                run.error = str(error)
            else:
                run.status, run.error = "failed", f"Execution failed ({type(error).__name__}); inspect local worker diagnostics"
            run.report = f"# RepoFix {run.id}\nStatus: {run.status}\n{run.error}\nNo verified repair is claimed."
            try:
                context.artifact("report.md", run.report)
                context.checkpoint(run.next_node, "run_stopped", {"status": run.status, "error": run.error})
            except LeaseLost:
                pass
        finally:
            stopped.set()
            thread.join(timeout=2)
        return run.id
