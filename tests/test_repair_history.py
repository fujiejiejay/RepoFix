import json

from repofix.cli import demo_provider
from repofix.domain.models import Action, RepairPlan, Run, TaskRequest
from repofix.execution.workspace import fingerprint
from repofix.models.provider import ProviderPaused, ScriptedProvider
from repofix.services.tasks import TaskService


def test_regression_feedback_rollback_and_repair_survive_restart(settings):
    plan = RepairPlan(hypothesis="Correct 1-based pagination without changing tax", evidence=["src/demo_shop/catalog.py:8"],
                      target_files=["src/demo_shop/catalog.py"], steps=["Correct offset"], validation=["tests/test_pagination.py"])
    actions = [Action(kind="update_plan", plan=plan),
               Action(kind="replace_text", path="src/demo_shop/catalog.py", old="offset = page * page_size", new="offset = (page - 1) * page_size"),
               Action(kind="replace_text", path="src/demo_shop/catalog.py", old="amount * 1.1", new="amount * 1.2"),
               Action(kind="finish"), Action(kind="rollback_patch", query="baseline"),
               Action(kind="replace_text", path="src/demo_shop/catalog.py", old="offset = page * page_size", new="offset = (page - 1) * page_size"),
               Action(kind="finish")]
    class PauseAfterRollback(ScriptedProvider):
        def decide(self, messages):
            if sum(message.get("role") == "assistant" for message in messages) == 5:
                raise ProviderPaused("Fixture restart after rollback")
            return super().decide(messages)
    service = TaskService(settings, PauseAfterRollback(actions))
    before = fingerprint(__import__('pathlib').Path(service.settings.repositories()["demo-pagination"].path))
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix pagination"))
    service.process_one(run_id)
    paused = service.store.get(run_id)
    from repofix.execution.workspace import Workspace
    workspace = Workspace(settings.data_dir, run_id)
    assert paused.status == "paused_provider" and paused.active_patch_hash == "baseline"
    assert fingerprint(workspace.work) == fingerprint(workspace.base)
    restarted = TaskService(settings, ScriptedProvider(actions))
    assert restarted.store.resume(run_id)
    restarted.process_one(run_id)
    run = restarted.store.get(run_id)
    assert run.status == "verified", run.error
    assert len(run.attempts) == 2 and len(run.plans) == 2
    assert run.attempts[0].feedback["regressions"] == ["tests.test_common::test_tax"]
    assert run.attempts[1].parent_hash == "baseline"
    assert "independent" not in run.attempts[0].results
    assert run.active_patch_hash == run.best_patch_hash
    assert "amount * 1.2" not in run.diff
    assert fingerprint(__import__('pathlib').Path(run.repository.path)) == before
    assert "Repair plans" in run.report and "Candidate history" in run.report
    assert Run.model_validate_json(run.model_dump_json()).attempts[1].patch_hash == run.active_patch_hash


def test_duplicate_candidate_stops_loop(settings):
    actions = [Action(kind="replace_text", path="src/demo_shop/catalog.py", old="offset = page * page_size", new="offset = (page + 1) * page_size"),
               Action(kind="finish"), Action(kind="finish")]
    service = TaskService(settings, ScriptedProvider(actions))
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    service.process_one(run_id)
    run = service.store.get(run_id)
    assert run.status == "verification_failed" and "Repeated candidate" in run.error
    assert run.patch_attempts == 1


def test_protected_rollback_snapshot_rejected(settings, tmp_path):
    from repofix.domain.models import Change
    from repofix.execution.workspace import PolicyError, Workspace
    import pytest
    repo = settings.repositories()["demo-pagination"]
    workspace = Workspace(tmp_path, "a" * 32)
    workspace.prepare(repo, fingerprint(__import__('pathlib').Path(repo.path)))
    with pytest.raises(PolicyError, match="protected"):
        workspace.restore([Change(path="tests/test_pagination.py", before_hash=None, content="")], repo)


def test_legacy_payload_loads_with_new_defaults(settings):
    service = TaskService(settings, demo_provider("pagination"))
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    data = json.loads(service.store.get(run_id).model_dump_json())
    for key in ["plans", "attempts", "diagnosis", "provider_attempts", "schema_version"]:
        del data[key]
    run = Run.model_validate(data)
    assert run.schema_version == 2 and not run.attempts and run.diagnosis is None
