import pytest
from sqlalchemy import update

from repofix.domain.models import TaskRequest
from repofix.persistence.store import LeaseLost
from repofix.services.tasks import TaskService


def test_delivery_deduplication(settings):
    service = TaskService(settings)
    request = TaskRequest(repository="demo-pagination", issue="Fix")
    first = service.create(request, "delivery-1")
    assert service.create(request, "delivery-1") == first
    assert len(service.store.list()) == 1


def test_only_one_worker_claims_a_task(settings):
    service = TaskService(settings)
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    assert service.store.claim("a", 60, run_id)
    assert service.store.claim("b", 60, run_id) is None


def test_expired_worker_is_fenced(settings):
    service = TaskService(settings)
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    run = service.store.claim("old", 60, run_id)
    with service.store.engine.begin() as connection:
        connection.execute(update(service.store.runs).where(service.store.runs.c.id == run_id).values(lease_until=0))
    assert service.store.claim("new", 60, run_id)
    with pytest.raises(LeaseLost):
        service.store.save(run, "old", "stale")


def test_event_cursor_and_checkpoint_are_consistent(settings):
    service = TaskService(settings)
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    run = service.store.claim("owner",60,run_id)
    run.status = "running"
    run.next_node = "decide_action"
    service.store.save(run,"owner","checkpoint",{"stage":"test"})
    event = service.store.event_list(run_id)[0]
    assert service.store.get(run_id).next_node == "decide_action"
    assert service.store.event_list(run_id,event["id"]) == []


def test_cancel_without_worker_finalizes_immediately(settings):
    service = TaskService(settings)
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    service.store.cancel(run_id)
    run = service.store.get(run_id)
    assert run.status == "cancelled" and "cancelled" in run.report
    assert service.store.claim("worker", 60, run_id) is None
    assert service.store.event_list(run_id)[-1]["kind"] == "cancelled"


def test_cancel_while_leased_is_left_to_the_owner(settings):
    service = TaskService(settings)
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    assert service.store.claim("owner", 60, run_id)
    service.store.cancel(run_id)
    assert service.store.get(run_id).status == "running"
    assert not service.store.active(run_id, "owner")
