"""Fresh-copy test runs and bounded JUnit parsing for local and Docker backends."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from ..config import Settings
from ..domain.models import CheckSpec, Repository, TestResult
from .docker import docker_cli
from .process import clean_environment, execute
from .workspace import PolicyError, copy_tree, safe_path


def parse_report(path: Path, result: TestResult) -> TestResult:
    if not path.exists() or path.stat().st_size > 2_000_000:
        return result
    raw = path.read_bytes()
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        return result
    try:
        root = ET.fromstring(raw)
        for case in root.iter("testcase"):
            name = f"{case.get('classname', '')}::{case.get('name', '')}"
            if case.find("failure") is not None or case.find("error") is not None:
                result.failed.append(name)
            elif case.find("skipped") is not None:
                result.skipped.append(name)
            else:
                result.passed.append(name)
        result.report_valid = bool(result.failed or result.passed or result.skipped)
    except ET.ParseError:
        pass
    return result


def anchor_pytest_root(source: Path) -> None:
    """Keep JUnit identities relative to the repository copy.

    Without a config file pytest walks up from the temporary copy and may adopt a
    control-plane project as rootdir, which embeds the random temp path in every
    test identity and breaks repeatable reproduction.
    """
    if (source / "pytest.ini").exists():
        return
    pyproject = source / "pyproject.toml"
    if pyproject.is_file() and "[tool.pytest.ini_options]" in pyproject.read_text(encoding="utf-8", errors="replace"):
        return
    for name, marker in (("tox.ini", "[pytest]"), ("setup.cfg", "[tool:pytest]")):
        path = source / name
        if path.is_file() and marker in path.read_text(encoding="utf-8", errors="replace"):
            return
    (source / "pytest.ini").write_text("[pytest]\n", encoding="utf-8", newline="\n")


class TestRunner:
    __test__ = False

    def __init__(self, settings: Settings):
        self.settings = settings

    def image_id(self, repo: Repository) -> str:
        if self.settings.backend == "local":
            if not self.settings.allow_local:
                raise PolicyError("Local execution requires REPOFIX_ALLOW_LOCAL=true and trusted code")
            return f"local-python:{sys.version.split()[0]}"
        if self.settings.backend != "docker":
            raise PolicyError("Unknown execution backend")
        try:
            completed = subprocess.run([docker_cli(), "image", "inspect", "--format", "{{.Id}}", repo.image], capture_output=True, text=True, timeout=15, check=True)
        except (OSError, subprocess.SubprocessError) as error:
            raise PolicyError("Docker/image unavailable. Start Docker Desktop and build the runner image.") from error
        return completed.stdout.strip()

    def run(self, root: Path, selectors: list[str], repo: Repository, active: Callable[[], bool], *, image: str, hidden: bool = False, timeout: float | None = None) -> TestResult:
        if not selectors or any(value.startswith("-") or ".." in value.split("/") or "\\" in value or ":" in value.replace("::", "") or value.startswith("/") for value in selectors):
            raise PolicyError("Invalid server-owned test selectors")
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="test-", dir=self.settings.data_dir) as temporary:
            temp = Path(temporary)
            source, reports = temp / "repo", temp / "reports"
            copy_tree(root, source)
            anchor_pytest_root(source)
            reports.mkdir()
            reports.chmod(0o777)
            if hidden:
                if not repo.hidden_tests:
                    raise PolicyError("Independent tests must be configured")
                checks = Path(repo.hidden_tests)
                if not checks.is_dir():
                    raise PolicyError("Independent test directory is missing")
                copy_tree(checks, source / "repofix_checks")
            report = reports / "junit.xml"
            args = ["-m", "pytest", *selectors, "-q", "-p", "no:cacheprovider"]
            container = "repofix-" + uuid4().hex
            if self.settings.backend == "local":
                if not self.settings.allow_local:
                    raise PolicyError("Explicit local execution opt-in required")
                command = [sys.executable, *args, f"--junitxml={report}"]
            else:
                command = [docker_cli(), "run", "--rm", "--name", container, "--network", "none", "--read-only",
                    "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "128",
                    "--memory", "512m", "--cpus", "1", "--user", "1000:1000", "--tmpfs", "/tmp:rw,size=64m",
                    "--mount", f"type=bind,source={source.resolve()},target=/workspace,readonly",
                    "--mount", f"type=bind,source={reports.resolve()},target=/reports", "--workdir", "/workspace",
                    "-e", "PYTHONPATH=/workspace/src:/workspace", "-e", "PYTHONDONTWRITEBYTECODE=1",
                    "-e", "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1", image, "python", *args, "--junitxml=/reports/junit.xml"]
            try:
                code, output, timed_out, cancelled, seconds = execute(command, source, clean_environment(source, temp), timeout or self.settings.test_timeout, active)
            finally:
                if self.settings.backend == "docker":
                    subprocess.run([docker_cli(), "rm", "-f", container], capture_output=True, timeout=15)
            result = parse_report(report, TestResult(exit_code=code, output=output, timed_out=timed_out, cancelled=cancelled, seconds=round(seconds, 3)))
            return result

    def run_check(self, root: Path, spec: CheckSpec, active: Callable[[], bool], *, image: str,
                  timeout: float | None = None) -> TestResult:
        """Server-owned tools/paths only. No model-provided shell or arbitrary arguments."""
        for name in spec.paths:
            if name.startswith("-") or not safe_path(root, name).exists():
                raise PolicyError("Checker paths must exist and be relative repository paths")
        args = (["-m", "ruff", "check", "--no-cache", "--", *spec.paths] if spec.kind == "ruff" else
                ["-m", "mypy", "--cache-dir=/tmp/mypy-cache" if self.settings.backend == "docker" else "--no-incremental", "--", *spec.paths])
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="check-", dir=self.settings.data_dir) as temporary:
            temp = Path(temporary)
            source = temp / "repo"
            copy_tree(root, source)
            container = "repofix-" + uuid4().hex
            if self.settings.backend == "local":
                if not self.settings.allow_local:
                    raise PolicyError("Explicit local execution opt-in required")
                command = [sys.executable, *args]
            else:
                command = [docker_cli(), "run", "--rm", "--name", container, "--network", "none", "--read-only",
                           "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "128",
                           "--memory", "512m", "--cpus", "1", "--user", "1000:1000", "--tmpfs", "/tmp:rw,size=64m",
                           "--mount", f"type=bind,source={source.resolve()},target=/workspace,readonly",
                           "--workdir", "/workspace", "-e", "PYTHONPATH=/workspace/src:/workspace",
                           "-e", "PYTHONDONTWRITEBYTECODE=1", image, "python", *args]
            try:
                code, output, timed_out, cancelled, seconds = execute(command, source, clean_environment(source, temp),
                                                                    timeout or self.settings.test_timeout, active)
            finally:
                if self.settings.backend == "docker":
                    subprocess.run([docker_cli(), "rm", "-f", container], capture_output=True, timeout=15)
            valid = code in {0, 1} and "No module named" not in output and not timed_out and not cancelled
            return TestResult(exit_code=code, output=output, timed_out=timed_out, cancelled=cancelled,
                              seconds=round(seconds, 3), report_valid=valid,
                              passed=[f"check:{spec.kind}"] if code == 0 and valid else [],
                              failed=[f"check:{spec.kind}"] if code != 0 and valid else [])
