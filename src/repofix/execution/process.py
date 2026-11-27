"""Bounded process runner; task code never inherits provider credentials."""
from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path


def clean_environment(root: Path, temporary: Path) -> dict[str, str]:
    keep = ("PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "LD_LIBRARY_PATH")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env.update({"HOME": str(temporary), "USERPROFILE": str(temporary), "TEMP": str(temporary), "TMP": str(temporary),
                "PYTHONPATH": os.pathsep.join([str(root / "src"), str(root)]),
                "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONNOUSERSITE": "1"})
    return env


def stop_process(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"), "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=10)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait(timeout=10)


def execute(command: list[str], cwd: Path, env: dict[str, str], timeout: float, active: Callable[[], bool]) -> tuple[int, str, bool, bool, float]:
    started = time.monotonic()
    timed_out = cancelled = False
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
        try:
            while process.poll() is None:
                if not active():
                    cancelled = True
                    stop_process(process)
                    break
                if time.monotonic() - started > timeout or os.fstat(output.fileno()).st_size > 2_000_000:
                    timed_out = True
                    stop_process(process)
                    break
                time.sleep(0.1)
        finally:
            stop_process(process)
        output.seek(0)
        if os.fstat(output.fileno()).st_size > 80000:
            head = output.read(40000)
            output.seek(-40000, os.SEEK_END)
            raw = head + b"\n[RepoFix: middle of process output omitted]\n" + output.read(40000)
        else:
            raw = output.read(80000)
        text = raw.decode("utf-8", errors="replace")
    return process.returncode, text, timed_out, cancelled, time.monotonic() - started
