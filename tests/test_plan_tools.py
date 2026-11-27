from types import SimpleNamespace

import pytest

from repofix.domain.models import Action, RepairPlan, TaskRequest
from repofix.execution.workspace import PolicyError, Workspace, fingerprint
from repofix.models.provider import ChatProvider
from repofix.services.tasks import TaskService
from repofix.tools.repository import perform


def context(settings, tmp_path):
    service = TaskService(settings)
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix", failure_log="untrusted\ncaller log"))
    run = service.store.get(run_id)
    workspace = Workspace(tmp_path, run_id)
    workspace.prepare(run.repository, fingerprint(__import__('pathlib').Path(run.repository.path)))
    return SimpleNamespace(run=run, workspace=workspace, provider=ChatProvider(settings), artifact=lambda *args: None)


def test_live_edits_require_confirmed_cited_plan(settings, tmp_path):
    ctx = context(settings, tmp_path)
    edit = Action(kind="replace_text", path="src/demo_shop/catalog.py", old="offset = page * page_size", new="offset = (page - 1) * page_size")
    with pytest.raises(PolicyError, match="update_plan"):
        perform(ctx, edit)
    plan = RepairPlan(hypothesis="Fix page offset", evidence=["src/demo_shop/catalog.py:8"],
                      target_files=["src/demo_shop/catalog.py"], steps=["Correct offset"], validation=["tests/test_pagination.py"])
    perform(ctx, Action(kind="update_plan", plan=plan))
    perform(ctx, Action(kind="update_plan", plan=plan))
    assert len(ctx.run.plans) == 1  # Idempotent plan replay.
    assert perform(ctx, edit)["status"] == "applied"


def test_plan_cannot_cite_missing_files_or_secrets(settings, tmp_path):
    ctx = context(settings, tmp_path)
    for reference in ["missing.py:1", "../secrets:1", ".env:1"]:
        plan = RepairPlan(hypothesis="hypothesis", evidence=[reference], target_files=["src/demo_shop/catalog.py"], steps=["inspect"], validation=["pytest"])
        with pytest.raises(PolicyError):
            perform(ctx, Action(kind="update_plan", plan=plan))


def test_raw_log_reads_are_bounded_and_do_not_expose_hidden_results(settings, tmp_path):
    ctx = context(settings, tmp_path)
    result = perform(ctx, Action(kind="read_failure_log", query="reported", start_line=2, end_line=2))
    assert result["content"] == "2: caller log"
    assert "independent" not in str(result)
    with pytest.raises(PolicyError):
        perform(ctx, Action(kind="read_failure_log", end_line=500))
