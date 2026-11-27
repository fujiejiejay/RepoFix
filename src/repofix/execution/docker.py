"""Locate Docker Desktop even when a long-lived app has an older Windows PATH."""
import os
import shutil
from pathlib import Path


def find_docker() -> str | None:
    found = shutil.which("docker")
    if found:
        return found
    if os.name == "nt":
        for folder in [os.environ.get("ProgramFiles", "C:/Program Files"), os.environ.get("ProgramW6432", "C:/Program Files")]:
            candidate = Path(folder) / "Docker/Docker/resources/bin/docker.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def docker_cli() -> str:
    return find_docker() or "docker"
