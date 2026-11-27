from repofix.cli import DEMO_CASES, demo_provider
from repofix.domain.models import Action, TaskRequest
from repofix.models.provider import ProviderPaused, ScriptedProvider
from repofix.services.tasks import TaskService
import pytest


@pytest.mark.parametrize("case", list(DEMO_CASES))
def test_real_subprocess_repair_and_clean_verification(settings, case):
    service = TaskService(settings, demo_provider(case))
    run_id = service.create(TaskRequest(repository=f"demo-{case}", issue=DEMO_CASES[case][0]))
    service.process_one(run_id)
    run = service.store.get(run_id)
    assert run.status == "verified", run.error
    assert run.baseline.failed
    assert run.verification["visible"].exit_code == 0
    assert len(run.verification["independent"].passed) >= 3
    assert "catalog.py" in run.diff
    assert service.store.event_list(run_id)[-1]["kind"] == "run_finished"


def test_sample_hardcoding_is_rejected_by_independent_tests(settings):
    provider = ScriptedProvider([
        Action(kind="replace_text", path="src/demo_shop/catalog.py", old="offset = page * page_size", new="offset = (page - 1) * page_size\n    if not items:\n        return [999]"),
        Action(kind="finish"),
    ])
    service = TaskService(settings, provider)
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix pagination"))
    service.process_one(run_id)
    run = service.store.get(run_id)
    assert run.verification["visible"].exit_code == 0
    assert run.status == "verification_failed"
    assert run.verification["independent"].failed
    assert run.patch_attempts == 1


def test_no_patch_is_not_success(settings):
    service = TaskService(settings, ScriptedProvider([Action(kind="finish")]))
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix pagination"))
    service.process_one(run_id)
    assert service.store.get(run_id).status == "verification_failed"


def test_provider_pause_resume_does_not_repeat_baseline(settings):
    class Paused:
        def decide(self, messages):
            raise ProviderPaused("HTTP 429 fixture")
    service = TaskService(settings, Paused())
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix pagination"))
    service.process_one(run_id)
    assert service.store.get(run_id).status == "paused_provider"
    assert service.store.get(run_id).next_node == "decide_action"
    assert service.store.resume(run_id)
    assert service.store.get(run_id).status == "queued"
    service.provider = demo_provider("pagination")
    service.process_one(run_id)
    assert service.store.get(run_id).status == "verified"
    events = service.store.event_list(run_id)
    assert sum(event["kind"] == "failure_reproduced" for event in events) == 1


def test_cancel_before_worker_prevents_execution(settings):
    service = TaskService(settings, demo_provider("pagination"))
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix pagination"))
    service.store.cancel(run_id)
    assert service.store.get(run_id).status == "cancelled"
    service.process_one(run_id)
    assert service.store.get(run_id).status == "cancelled"
    assert service.store.get(run_id).steps == 0


def test_unrelated_skips_do_not_block_verification():
    from types import SimpleNamespace
    from repofix.domain.models import Repository, Run, TestResult as Result
    from repofix.graph.nodes.verify_patch import visible_passed
    run = Run(request=TaskRequest(repository="fixture", issue="Fix"),
              repository=Repository(path="unused", target_tests=["tests"]), revision="a" * 40)
    run.baseline = Result(exit_code=1, failed=["tests.test_a::test_x"], passed=["tests.test_b::test_y"], report_valid=True)
    run.verification = {"visible": Result(exit_code=0, passed=["tests.test_a::test_x", "tests.test_b::test_y"],
                                          skipped=["tests.test_c::test_platform"], report_valid=True)}
    assert visible_passed(SimpleNamespace(run=run))
    run.verification["visible"] = Result(exit_code=0, passed=["tests.test_b::test_y"],
                                         skipped=["tests.test_a::test_x"], report_valid=True)
    assert not visible_passed(SimpleNamespace(run=run))


def test_explicit_local_opt_in_required(settings):
    settings.allow_local = False
    service = TaskService(settings, demo_provider("pagination"))
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix pagination"))
    service.process_one(run_id)
    assert service.store.get(run_id).status == "environment_blocked"


def test_unknown_repository_rejected(settings):
    service = TaskService(settings)
    with pytest.raises(ValueError, match="not registered"):
        service.create(TaskRequest(repository="../../", issue="Fix"))
