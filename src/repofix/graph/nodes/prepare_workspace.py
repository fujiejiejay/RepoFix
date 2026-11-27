"""Resolve the fixed environment and materialize an immutable source baseline."""
from langgraph.runtime import Runtime

from ...execution.workspace import PolicyError, copy_tree, fingerprint, require_hidden_tests
from ...services.execution import Execution
from ..state import GraphState


def prepare_workspace(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    ctx.run.image_id = ctx.runner.image_id(ctx.run.repository)
    source = require_hidden_tests(ctx.run.repository.hidden_tests)
    ctx.workspace.prepare(ctx.run.repository, ctx.run.revision)
    checks = ctx.workspace.root / "private-checks"
    marker = ctx.workspace.root / "checks.sha"
    if marker.exists():
        if marker.read_text() != fingerprint(checks):
            raise PolicyError("Independent verification contract changed")
    else:
        copy_tree(source, checks)
        marker.write_text(fingerprint(checks))
    require_hidden_tests(str(checks))
    ctx.run.repository.hidden_tests = str(checks.resolve())
    return ctx.checkpoint("reproduce_failure", "workspace_prepared", {"revision": ctx.run.revision, "environment": ctx.run.image_id})
