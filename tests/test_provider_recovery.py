import httpx
import pytest
from sqlalchemy import update

from repofix.cli import demo_provider
from repofix.domain.models import TaskRequest, now
from repofix.models.provider import ChatProvider, Decision, ProviderPaused, retry_delay
from repofix.services.tasks import TaskService


@pytest.mark.parametrize("calls", [[], [{"function": {"name": "wrong", "arguments": "{}"}}],
                                  [{"function": {"name": "perform_action", "arguments": "{"}}],
                                  [{"function": {"name": "perform_action", "arguments": '{"kind":"rm"}'}}],
                                  [{"function": {"name": "perform_action", "arguments": '{"kind":"read_file","start_line":0}'}}],
                                  [{"function": {"name": "perform_action", "arguments": '{"kind":"finish"}'}}] * 2])
def test_invalid_calls_record_usage_before_validation(settings, calls):
    settings.model, settings.api_key = "fixture", "secret"
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
        "choices": [{"message": {"tool_calls": calls}}], "usage": {"prompt_tokens": 19, "completion_tokens": 7}})))
    with pytest.raises(ProviderPaused) as caught:
        ChatProvider(settings, client).decide([])
    assert caught.value.category == "protocol"
    assert caught.value.attempt.input_tokens == 19 and caught.value.attempt.output_tokens == 7


def test_format_correction_bounded_and_billable(settings):
    settings.model, settings.api_key = "fixture", "secret"
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
        "choices": [], "usage": {"prompt_tokens": 19, "completion_tokens": 7}})))
    service = TaskService(settings, ChatProvider(settings, client))
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    service.process_one(run_id)
    run = service.store.get(run_id)
    assert run.status == "paused_protocol" and run.protocol_retries == 3
    assert run.input_tokens == 57 and run.output_tokens == 21 and run.steps == 0
    assert len(run.provider_attempts) == 3


def test_protocol_correction_then_valid_response_preserves_original_call_ids(settings):
    scripted = demo_provider("pagination")
    ids = []
    class Recovering:
        broken = True
        def decide(self, messages):
            if self.broken:
                self.broken = False
                raise ProviderPaused("format fixture", "protocol")
            decision = scripted.decide(messages)
            assert isinstance(decision, Decision)
            decision.call_id = f"provider-{len(ids)}"
            ids.append(decision.call_id)
            return decision
    service = TaskService(settings, Recovering())
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    service.process_one(run_id)
    run = service.store.get(run_id)
    assert run.status == "verified", run.error
    assert [msg["tool_call_id"] for msg in run.messages if msg["role"] == "tool"] == ids


def test_retry_after_is_persisted_and_not_hot_retried(settings):
    settings.model, settings.api_key = "fixture", "secret"
    calls = []
    def respond(request):
        calls.append(request)
        return httpx.Response(429, json={}, headers={"Retry-After": "60"})
    service = TaskService(settings, ChatProvider(settings, httpx.Client(transport=httpx.MockTransport(respond))))
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    service.process_one(run_id)
    run = service.store.get(run_id)
    assert run.status == "retry_wait" and run.provider_error == "rate_limit"
    assert run.next_retry_at >= now() + 55 and not service.store.resume(run_id)
    assert service.process_one(run_id) is None and len(calls) == 1
    run.next_retry_at = now() - 1
    with service.store.engine.begin() as connection:
        connection.execute(update(service.store.runs).where(service.store.runs.c.id == run_id).values(payload=run.model_dump_json()))
    service.provider = demo_provider("pagination")
    service.process_one(run_id)
    assert service.store.get(run_id).status == "verified"
    assert sum(e["kind"] == "failure_reproduced" for e in service.store.event_list(run_id)) == 1


def test_retry_after_date_and_bad_value():
    from datetime import datetime, timezone
    from email.utils import format_datetime
    assert 55 <= retry_delay(format_datetime(datetime.fromtimestamp(now() + 60, timezone.utc))) <= 61
    assert retry_delay("bad") == 0
    assert retry_delay("inf") == 0 and retry_delay("NaN") == 0


def test_authentication_is_configuration_pause(settings):
    settings.model, settings.api_key = "fixture", "secret"
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(401, json={})))
    service = TaskService(settings, ChatProvider(settings, client))
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    service.process_one(run_id)
    run = service.store.get(run_id)
    assert run.status == "paused_configuration" and run.provider_error == "authentication"
    assert run.steps == 0 and run.provider_retries == 0


def test_automatic_transient_retries_stop_after_three(settings):
    settings.model, settings.api_key = "fixture", "secret"
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503, json={})))
    service = TaskService(settings, ChatProvider(settings, client))
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix"))
    for _ in range(4):
        service.process_one(run_id)
        run = service.store.get(run_id)
        run.next_retry_at = now() - 1
        with service.store.engine.begin() as connection:
            connection.execute(update(service.store.runs).where(service.store.runs.c.id == run_id).values(payload=run.model_dump_json()))
    assert run.status == "paused_provider" and run.provider_retries == 4
    assert service.process_one(run_id) is None and run.steps == 0
