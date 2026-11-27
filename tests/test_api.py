import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from repofix.api.app import create_app
from repofix.cli import demo_provider
from repofix.integrations.github import event_request, validate_signature
from repofix.services.tasks import TaskService


def test_authentication_covers_tasks_and_events(settings):
    settings.api_token="fixture-access"
    client=TestClient(create_app(settings))
    assert client.get('/api/tasks').status_code==401
    assert client.get('/api/tasks/anything/events').status_code==401
    assert client.get('/api/tasks',headers={"Authorization":"Bearer fixture-access"}).status_code==200


def test_task_create_validation_and_worker_separation(settings):
    service=TaskService(settings,demo_provider("pagination"))
    client=TestClient(create_app(settings,service))
    result=client.post('/api/tasks',json={"repository":"demo-pagination","issue":"Fix"})
    assert result.status_code==202
    run_id=result.json()["id"]
    assert client.get('/api/tasks/'+run_id).json()["status"]=="queued"
    assert client.post('/api/tasks',json={"repository":"../../","issue":"Fix"}).status_code==400
    assert client.get('/api/tasks/missing').status_code==404
    assert client.get('/').status_code==200


def test_sse_cursor_and_no_sensitive_config(settings):
    service=TaskService(settings,demo_provider("pagination"))
    client=TestClient(create_app(settings,service))
    run_id=service.create(__import__('repofix.domain.models',fromlist=['TaskRequest']).TaskRequest(repository="demo-pagination",issue="Fix"))
    service.store.cancel(run_id)
    response=client.get(f'/api/tasks/{run_id}/events')
    assert 'cancelled' in response.text
    task=client.get('/api/tasks/'+run_id).json()
    assert task["status"]=="cancelled"
    assert 'messages' not in task and 'hidden_tests' not in str(task)
    last=service.store.event_list(run_id)[-1]['id']
    assert 'data:' not in client.get(f'/api/tasks/{run_id}/events?after={last}').text


def test_webhook_signature_and_ignore(settings):
    settings.webhook_secret='fixture-secret'
    client=TestClient(create_app(settings))
    body=json.dumps({"action":"completed","workflow_run":{"conclusion":"success"}}).encode()
    signature='sha256='+hmac.new(settings.webhook_secret.encode(),body,hashlib.sha256).hexdigest()
    assert validate_signature(body,signature,settings.webhook_secret)
    assert not validate_signature(body+b'x',signature,settings.webhook_secret)
    assert client.post('/api/github/webhook',content=body).status_code==401
    response=client.post('/api/github/webhook',content=body,headers={'x-hub-signature-256':signature,'x-github-event':'workflow_run'})
    assert response.json()=={'ignored':True}


def test_successful_workflow_not_enqueued():
    assert event_request({'action':'completed','workflow_run':{'conclusion':'success'}},{}) is None
