import httpx
import pytest

from repofix.domain.models import Change, Repository, Run, TaskRequest
from repofix.execution.workspace import PolicyError
from repofix.integrations.github import GitHub, event_request


def test_foreign_head_repository_rejected():
    payload={"action":"completed","repository":{"full_name":"owner/repo"},"workflow_run":{"conclusion":"failure","head_repository":{"full_name":"foreign/repo"}}}
    with pytest.raises(PolicyError,match="first-party"):
        event_request(payload,{})


def test_non_default_branch_failure_is_ignored():
    payload={"action":"completed","repository":{"full_name":"owner/repo","default_branch":"main"},
             "workflow_run":{"conclusion":"failure","head_branch":"feature","head_repository":{"full_name":"owner/repo"}}}
    assert event_request(payload,{}) is None


def test_default_branch_failure_is_registered():
    payload={"action":"completed","repository":{"full_name":"owner/repo","default_branch":"main"},
             "workflow_run":{"conclusion":"failure","head_branch":"main","head_sha":"a"*40,"id":7,
                             "head_repository":{"full_name":"owner/repo"}}}
    request=event_request(payload,{"repo":Repository(path="unused",github="owner/repo",target_tests=["tests"])})
    assert request.repository=="repo" and request.revision=="a"*40


def test_draft_publishing_exact_base_and_idempotency():
    sha='a'*40
    run=Run(request=TaskRequest(repository='repo',issue='Fix'),repository=Repository(path='unused',github='owner/repo',target_tests=['tests']),revision=sha,status='verified',changes=[Change(path='src/a.py',before_hash='hash',content='x=2\n')],report='Verified fixture report')
    published=[]
    def response(request):
        path=request.url.path
        if path.endswith('/pulls') and request.method=='GET':
            return httpx.Response(200,json=published)
        if path=='/repos/owner/repo':
            return httpx.Response(200,json={'default_branch':'main'})
        if path.endswith('/git/ref/heads/main'):
            return httpx.Response(200,json={'object':{'sha':sha}})
        if path.endswith('/git/commits/'+sha):
            return httpx.Response(200,json={'tree':{'sha':'base-tree'}})
        if path.endswith('/git/blobs'):
            return httpx.Response(201,json={'sha':'blob'})
        if path.endswith('/git/trees'):
            return httpx.Response(201,json={'sha':'new-tree'})
        if path.endswith('/git/commits'):
            return httpx.Response(201,json={'sha':'new-commit'})
        if '/git/ref/heads/repofix/' in path:
            return httpx.Response(404,json={})
        if path.endswith('/git/refs'):
            return httpx.Response(201,json={})
        if path.endswith('/pulls') and request.method=='POST':
            import json
            assert json.loads(request.content)['draft'] is True
            published.append({'html_url':'https://github.com/owner/repo/pull/1'})
            return httpx.Response(201,json=published[0])
        raise AssertionError(path)
    github=GitHub('fixture-token',httpx.Client(transport=httpx.MockTransport(response)))
    assert github.publish(run).endswith('/1')
    assert github.publish(run).endswith('/1')
    assert len(published)==1


def test_unverified_task_cannot_publish():
    run=Run(request=TaskRequest(repository='repo',issue='Fix'),repository=Repository(path='x',target_tests=['tests'],github='owner/repo'),revision='a'*40)
    with pytest.raises(PolicyError,match='verified'):
        GitHub('fixture').publish(run)
