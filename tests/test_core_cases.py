import pytest

from evals.core_cases import CASES, materialize
from repofix.domain.models import TaskRequest
from repofix.services.tasks import TaskService


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_independent_synthetic_repairs(settings, tmp_path, monkeypatch, case):
    repo, provider = materialize(tmp_path, case)
    monkeypatch.setattr(settings, "repositories", lambda: {case.name: repo})
    service = TaskService(settings, provider)
    run_id = service.create(TaskRequest(repository=case.name, issue=case.issue))
    service.process_one(run_id)
    run = service.store.get(run_id)
    assert run.status == "verified", run.error
    assert run.plans[-1].source == "agent" and run.attempts[-1].results
    assert run.verification["independent"].passed
    if case.name == "cross_file":
        assert len(run.changes) == 2
    if case.name in {"import", "syntax"}:
        assert run.diagnosis.category == "code" and run.diagnosis.collection_error
        assert run.feedback["collection_resolved"]
