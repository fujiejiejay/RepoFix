import pytest

from repofix.cli import demo_provider
from repofix.domain.models import CheckSpec, TaskRequest, TestResult as Result
from repofix.execution.testing import TestRunner
from repofix.execution.workspace import PolicyError
from repofix.services.tasks import TaskService


def test_checker_command_isolated_and_no_shell(settings, tmp_path, monkeypatch):
    source = tmp_path / "source"
    (source / "src").mkdir(parents=True)
    (source / "src/a.py").write_text("x=1")
    settings.backend = "docker"
    commands = []
    def execute(command, cwd, env, timeout, active):
        commands.append(command)
        assert "REPOFIX_API_KEY" not in env
        return 0, "All checks passed", False, False, 0.1
    monkeypatch.setattr("repofix.execution.testing.execute", execute)
    monkeypatch.setattr("repofix.execution.testing.subprocess.run", lambda *args, **kwargs: None)
    result = TestRunner(settings).run_check(source, CheckSpec(kind="ruff"), lambda: True, image="sha256:fixture")
    assert result.report_valid and result.exit_code == 0
    command = commands[0]
    assert "--read-only" in command and command[command.index("--network") + 1] == "none"
    assert command[-6:] == ["-m", "ruff", "check", "--no-cache", "--", "src"]
    for path in ["--fix", "../x", "C:/secret", ".env"]:
        with pytest.raises(PolicyError):
            TestRunner(settings).run_check(source, CheckSpec(kind="mypy", paths=[path]), lambda: True, image="fixture")


def test_missing_checker_is_not_a_pass(settings, tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    monkeypatch.setattr("repofix.execution.testing.execute", lambda *args: (1, "No module named mypy", False, False, .1))
    result = TestRunner(settings).run_check(tmp_path, CheckSpec(kind="mypy"), lambda: True, image="local")
    assert not result.report_valid and result.exit_code != 0


def test_checker_failure_prevents_hidden_execution(settings, monkeypatch):
    repo = settings.repositories()["demo-pagination"]
    repo.checks = [CheckSpec(kind="mypy")]
    monkeypatch.setattr(settings, "repositories", lambda: {"fixture": repo})
    monkeypatch.setattr(TestRunner, "run_check", lambda *args, **kwargs: Result(exit_code=1, output="type mismatch", report_valid=True))
    service = TaskService(settings, demo_provider("pagination"))
    run_id = service.create(TaskRequest(repository="fixture", issue="Fix"))
    service.process_one(run_id)
    run = service.store.get(run_id)
    assert run.status != "verified" and "independent" not in run.verification
    assert run.verification["check:mypy"].exit_code == 1


def test_artifact_names_are_portable_and_cannot_create_windows_streams(tmp_path):
    from types import SimpleNamespace
    from repofix.services.execution import Execution
    ctx = SimpleNamespace(workspace=SimpleNamespace(root=tmp_path))
    for name in ["verify-1-check:ruff.json", "../secret", "report.md:stream"]:
        with pytest.raises(ValueError):
            Execution.artifact(ctx, name, "content")
    Execution.artifact(ctx, "verify-1-check-ruff.json", "content")
    assert (tmp_path / "artifacts/verify-1-check-ruff.json").read_text() == "content"


def test_duplicate_checkers_cannot_overwrite_failed_results():
    from repofix.domain.models import Repository
    with pytest.raises(ValueError, match="once"):
        Repository(path="fixture", target_tests=["tests"], checks=[CheckSpec(kind="ruff"), CheckSpec(kind="ruff", paths=["other"])])


def test_pytest_root_anchor_avoids_control_plane_config(tmp_path):
    from repofix.execution.testing import anchor_pytest_root
    source = tmp_path / "source"
    source.mkdir()
    anchor_pytest_root(source)
    assert (source / "pytest.ini").read_text() == "[pytest]\n"
    configured = tmp_path / "configured"
    configured.mkdir()
    (configured / "pyproject.toml").write_text("[tool.pytest.ini_options]\naddopts = ''\n")
    anchor_pytest_root(configured)
    assert not (configured / "pytest.ini").exists()


@pytest.mark.skipif(__import__('os').name != "nt", reason="Windows Docker Desktop discovery")
def test_docker_desktop_is_found_with_stale_path(tmp_path, monkeypatch):
    from repofix.execution.docker import find_docker
    executable = tmp_path / "Docker/Docker/resources/bin/docker.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"fixture")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr("repofix.execution.docker.shutil.which", lambda name: None)
    assert find_docker() == str(executable)
