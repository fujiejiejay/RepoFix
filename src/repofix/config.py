"""Server-owned configuration: callers cannot select arbitrary local paths or test commands."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .domain.models import Repository


@dataclass
class Settings:
    data_dir: Path
    repositories_file: Path
    database_url: str = ""
    backend: str = "docker"
    allow_local: bool = False
    model: str = ""
    api_key: str = ""
    base_url: str = "https://api.openai.com/v1"
    api_token: str = ""
    github_token: str = ""
    webhook_secret: str = ""
    input_price: float = 0
    output_price: float = 0
    lease_seconds: int = 120
    test_timeout: int = 90
    max_output_tokens: int = 4096
    tool_choice: str = ""
    redis_url: str = ""
    queue_stream: str = "repofix:tasks"
    queue_group: str = "repofix:workers"
    event_channel_prefix: str = "repofix:events:"
    compact: bool = True
    retrieve: bool = True
    reasoning_effort: str = ""

    @classmethod
    def from_env(cls) -> Settings:
        env = {}
        env_file = Path(".env")
        if env_file.is_file():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                key, separator, value = line.strip().partition("=")
                if separator and key.startswith("REPOFIX_"):
                    env[key] = value.strip().strip("\"'")
        env.update(os.environ)
        choice = env.get("REPOFIX_TOOL_CHOICE", "").strip().lower()
        if choice not in {"", "auto", "required"}:
            raise ValueError("REPOFIX_TOOL_CHOICE must be 'auto' or 'required'")
        effort = env.get("REPOFIX_REASONING_EFFORT", "").strip().lower()
        if effort not in {"", "none", "low", "medium", "high"}:
            raise ValueError("REPOFIX_REASONING_EFFORT must be none, low, medium, high or empty")
        return cls(
            data_dir=Path(env.get("REPOFIX_DATA_DIR", ".repofix")).resolve(),
            repositories_file=Path(env.get("REPOFIX_REPOSITORIES", "config/repositories.json")).resolve(),
            database_url=env.get("REPOFIX_DATABASE_URL", ""),
            backend=env.get("REPOFIX_BACKEND", "docker"),
            allow_local=env.get("REPOFIX_ALLOW_LOCAL", "false").lower() == "true",
            model=env.get("REPOFIX_MODEL", ""), api_key=env.get("REPOFIX_API_KEY", ""),
            base_url=env.get("REPOFIX_BASE_URL", "https://api.openai.com/v1"),
            api_token=env.get("REPOFIX_API_TOKEN", ""),
            github_token=env.get("REPOFIX_GITHUB_TOKEN", ""),
            webhook_secret=env.get("REPOFIX_WEBHOOK_SECRET", ""),
            input_price=float(env.get("REPOFIX_INPUT_PRICE_PER_MILLION", "0")),
            output_price=float(env.get("REPOFIX_OUTPUT_PRICE_PER_MILLION", "0")),
            max_output_tokens=max(256, min(16000, int(env.get("REPOFIX_MAX_OUTPUT_TOKENS", "4096")))),
            tool_choice=choice,
            redis_url=env.get("REPOFIX_REDIS_URL", ""),
            queue_stream=env.get("REPOFIX_QUEUE_STREAM", "repofix:tasks"),
            queue_group=env.get("REPOFIX_QUEUE_GROUP", "repofix:workers"),
            event_channel_prefix=env.get("REPOFIX_EVENT_PREFIX", "repofix:events:"),
            compact=env.get("REPOFIX_COMPACT", "true").lower() == "true",
            retrieve=env.get("REPOFIX_RETRIEVE", "true").lower() == "true",
            reasoning_effort=effort,
        )

    def repositories(self) -> dict[str, Repository]:
        raw = json.loads(self.repositories_file.read_text(encoding="utf-8-sig"))
        result = {}
        for key, item in raw.items():
            repo = Repository.model_validate(item)
            repo.path = str((self.repositories_file.parent / repo.path).resolve())
            if repo.hidden_tests:
                repo.hidden_tests = str((self.repositories_file.parent / repo.hidden_tests).resolve())
            result[key] = repo
        return result
