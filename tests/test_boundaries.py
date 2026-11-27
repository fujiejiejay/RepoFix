import subprocess

from repofix.cli import demo_provider
from repofix.domain.models import Budget, Repository, TaskRequest, TestResult as Result
from repofix.execution.testing import TestRunner
from repofix.execution.workspace import Workspace, resolve_revision
from repofix.models.provider import ScriptedProvider
from repofix.domain.models import Action
from repofix.services.tasks import TaskService


def test_step_budget_cannot_be_bypassed(settings):
    service=TaskService(settings,demo_provider('pagination'))
    run_id=service.create(TaskRequest(repository='demo-pagination',issue='Fix',budget=Budget(max_steps=1)))
    service.process_one(run_id)
    run=service.store.get(run_id)
    assert run.status=='budget_exhausted' and run.steps==1


def test_nonfailing_baseline_is_not_a_repair(settings,monkeypatch):
    monkeypatch.setattr(TestRunner,'run',lambda *a,**k:Result(exit_code=0,passed=['a::test_ok'],report_valid=True))
    service=TaskService(settings,demo_provider('pagination'))
    run_id=service.create(TaskRequest(repository='demo-pagination',issue='Fix'))
    service.process_one(run_id)
    assert service.store.get(run_id).status=='not_reproduced'


def test_flaky_baseline_stops_before_model(settings,monkeypatch):
    results=iter([Result(exit_code=1,failed=['a::test_one'],report_valid=True),Result(exit_code=1,failed=['a::test_two'],report_valid=True)])
    monkeypatch.setattr(TestRunner,'run',lambda *a,**k:next(results))
    service=TaskService(settings,ScriptedProvider([Action(kind='finish')]))
    run_id=service.create(TaskRequest(repository='demo-pagination',issue='Fix'))
    service.process_one(run_id)
    assert service.store.get(run_id).status=='not_reproduced'
    assert service.store.get(run_id).steps==0


def test_docker_command_has_isolation_and_no_provider_credentials(settings,tmp_path,monkeypatch):
    source=tmp_path/'source'
    source.mkdir()
    (source/'a.py').write_text('x=1')
    settings.backend='docker'
    commands=[]
    def fake_execute(command,cwd,env,timeout,active):
        commands.append(command)
        assert 'REPOFIX_API_KEY' not in env
        return 1,'fixture failure',False,False,0.1
    monkeypatch.setattr('repofix.execution.testing.execute',fake_execute)
    monkeypatch.setattr('repofix.execution.testing.subprocess.run',lambda *a,**k:None)
    TestRunner(settings).run(source,['tests'],Repository(path=str(source),target_tests=['tests']),lambda:True,image='sha256:fixture')
    command=commands[0]
    assert command[command.index('--network')+1]=='none'
    assert command[command.index('--user')+1]=='1000:1000'
    assert '--read-only' in command and '--cap-drop' in command
    assert not any('docker.sock' in value for value in command)


def test_git_snapshot_pins_old_commit_and_preserves_ci(tmp_path):
    root=tmp_path/'repo'
    root.mkdir()
    def git(*args):
        return subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True,text=True).stdout.strip()
    git('init')
    (root/'src').mkdir()
    (root/'src/a.py').write_text('x=1\n')
    (root/'.github/workflows').mkdir(parents=True)
    (root/'.github/workflows/ci.yml').write_text('name: CI')
    git('add','.')
    git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false','commit','-m','baseline')
    repo=Repository(path=str(root),target_tests=['tests'])
    sha=resolve_revision(repo,None)
    (root/'src/a.py').write_text('x=999\n')
    workspace=Workspace(tmp_path/'data','d'*32)
    workspace.prepare(repo,sha)
    assert (workspace.work/'src/a.py').read_text()=='x=1\n'
    assert (workspace.work/'.github/workflows/ci.yml').is_file()
    assert not (workspace.work/'.git').exists()


def test_broken_independent_test_configuration_blocks_environment(settings, tmp_path):
    from sqlalchemy import update
    service=TaskService(settings,demo_provider('pagination'))
    run_id=service.create(TaskRequest(repository='demo-pagination',issue='Fix'))
    run=service.store.get(run_id)
    run.repository.hidden_tests=str(tmp_path/'missing-checks')
    with service.store.engine.begin() as connection:
        connection.execute(update(service.store.runs).where(service.store.runs.c.id==run_id).values(payload=run.model_dump_json()))
    service.process_one(run_id)
    assert service.store.get(run_id).status=='environment_blocked'
