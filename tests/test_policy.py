import sys

import pytest

from repofix.domain.models import Repository, TestResult as Result
from repofix.execution.process import clean_environment, execute
from repofix.execution.testing import parse_report
from repofix.execution.workspace import PolicyError, Workspace, copy_tree, fingerprint, require_hidden_tests, safe_path


@pytest.mark.parametrize("path", ["../secret", "/etc/passwd", "C:/secrets", "src/../../x", "src\\x.py", ".git/config", ".env", ".env.local"])
def test_path_escape_and_secrets_denied(tmp_path, path):
    with pytest.raises(PolicyError):
        safe_path(tmp_path, path)


def test_snapshot_preserves_ci_but_excludes_secrets(tmp_path):
    source = tmp_path / "source"
    (source / ".github/workflows").mkdir(parents=True)
    (source / ".github/workflows/ci.yml").write_text("name: CI")
    (source / ".env").write_text("secret")
    copy_tree(source, tmp_path / "copy")
    assert (tmp_path / "copy/.github/workflows/ci.yml").exists()
    assert not (tmp_path / "copy/.env").exists()


def test_protected_test_edits_rejected(tmp_path):
    source = tmp_path / "source"
    (source / "tests").mkdir(parents=True)
    (source / "src").mkdir()
    (source / "tests/test_a.py").write_text("assert False")
    (source / "src/a.py").write_text("x=1")
    repo = Repository(path=str(source), snapshot=True, target_tests=["tests"])
    workspace = Workspace(tmp_path / "data", "a" * 32)
    workspace.prepare(repo, fingerprint(source))
    (workspace.work / "tests/test_a.py").write_text("assert True")
    with pytest.raises(PolicyError, match="Protected"):
        workspace.changes(repo)


def test_patch_replayed_in_clean_baseline(tmp_path):
    source = tmp_path / "source"
    (source / "src").mkdir(parents=True)
    (source / "src/a.py").write_text("x=1\n")
    repo = Repository(path=str(source), snapshot=True, target_tests=["tests"])
    workspace = Workspace(tmp_path / "data", "b" * 32)
    workspace.prepare(repo, fingerprint(source))
    (workspace.work / "src/a.py").write_text("x=2\n")
    changes, _ = workspace.changes(repo)
    root = workspace.replay(changes, repo, 1)
    assert (root / "src/a.py").read_text() == "x=2\n"
    assert (workspace.base / "src/a.py").read_text() == "x=1\n"
    changes[0].before_hash = "wrong"
    with pytest.raises(PolicyError, match="hash"):
        workspace.replay(changes, repo, 2)


def test_subprocess_does_not_inherit_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("REPOFIX_API_KEY", "fixture-secret")
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-secret")
    env = clean_environment(tmp_path, tmp_path)
    code, output, *_ = execute([sys.executable, "-c", "import os;print('REPOFIX_API_KEY' in os.environ or 'GITHUB_TOKEN' in os.environ)"], tmp_path, env, 5, lambda: True)
    assert code == 0 and output.strip() == "False"


def test_timeout_terminates_process(tmp_path):
    result = execute([sys.executable, "-c", "import time;time.sleep(20)"], tmp_path, clean_environment(tmp_path, tmp_path), .2, lambda: True)
    assert result[2] and result[4] < 8


def test_cancel_terminates_process(tmp_path):
    result = execute([sys.executable, "-c", "import time;time.sleep(20)"], tmp_path, clean_environment(tmp_path, tmp_path), 5, lambda: False)
    assert result[3]


def test_invalid_junit_not_accepted(tmp_path):
    path = tmp_path / "report.xml"
    path.write_text("<!DOCTYPE x><testsuite><testcase name='fake'/></testsuite>")
    assert not parse_report(path, Result(exit_code=0)).report_valid


def test_junit_skip_is_not_pass(tmp_path):
    path = tmp_path / "report.xml"
    path.write_text('<testsuite><testcase classname="a" name="b"><skipped/></testcase></testsuite>')
    result = parse_report(path, Result(exit_code=0))
    assert not result.passed and result.skipped


def test_bounded_output_keeps_head_and_final_exception(tmp_path):
    command = [sys.executable, "-c", "print('original cause'); print('noise' * 30000); print('ValueError: final exception')"]
    code, output, *_ = execute(command, tmp_path, clean_environment(tmp_path, tmp_path), 5, lambda: True)
    assert code == 0 and len(output) < 81000
    assert "original cause" in output and "ValueError: final exception" in output and "omitted" in output


def test_independent_test_configuration_is_validated(tmp_path):
    with pytest.raises(PolicyError, match="required"):
        require_hidden_tests(None)
    with pytest.raises(PolicyError, match="missing"):
        require_hidden_tests(str(tmp_path / "absent"))
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(PolicyError, match="no test"):
        require_hidden_tests(str(empty))
    (empty / "test_contract.py").write_text("def test_ok():\n    assert True\n")
    assert require_hidden_tests(str(empty)) == empty


def test_persisted_verification_output_is_bounded():
    from repofix.graph.nodes.review_verification import bounded_output
    text = "head-" + "x" * 30000 + "-tail"
    bounded = bounded_output(text)
    assert len(bounded) < 9000 and bounded.startswith("head-") and bounded.endswith("-tail")


def test_baseline_marker_mismatch_is_rejected(tmp_path):
    source = tmp_path / "source"
    (source / "src").mkdir(parents=True)
    (source / "src/a.py").write_text("x=1\n")
    repo = Repository(path=str(source), snapshot=True, target_tests=["tests"])
    workspace = Workspace(tmp_path / "data", "c" * 32)
    workspace.prepare(repo, fingerprint(source))
    (workspace.root / "baseline.sha").write_text("deadbeef")
    with pytest.raises(PolicyError, match="Immutable"):
        workspace.changes(repo)
