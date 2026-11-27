"""Task, tool, evidence and durable run contracts."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


def now() -> float:
    return datetime.now(timezone.utc).timestamp()


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Budget(StrictModel):
    max_steps: int = Field(default=30, ge=1, le=200)
    max_patch_attempts: int = Field(default=3, ge=1, le=10)
    max_seconds: int = Field(default=600, ge=10, le=3600)
    max_tokens: int = Field(default=60000, ge=1000, le=1000000)


class TaskRequest(StrictModel):
    repository: str = Field(min_length=1, max_length=100)
    issue: str = Field(min_length=1, max_length=16000)
    revision: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{40}$")
    failure_log: str = Field(default="", max_length=32000)
    budget: Budget = Field(default_factory=Budget)


class CheckSpec(StrictModel):
    kind: Literal["ruff", "mypy"]
    paths: list[str] = Field(default_factory=lambda: ["src"], min_length=1, max_length=20)


class Repository(StrictModel):
    path: str
    allowed_paths: list[str] = Field(default_factory=lambda: ["src/"])
    target_tests: list[str] = Field(min_length=1)
    regression_tests: list[str] = Field(default_factory=list)
    hidden_tests: str | None = None
    hidden_min_cases: int = Field(default=1, ge=1)
    image: str = "repofix-python:local"
    snapshot: bool = False
    github: str | None = None
    checks: list[CheckSpec] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def unique_checks(self):
        if len({check.kind for check in self.checks}) != len(self.checks):
            raise ValueError("Register each checker kind once; combine its paths in one CheckSpec")
        return self


class RepairPlan(StrictModel):
    version: int = Field(default=1, ge=1)
    hypothesis: str = Field(min_length=1, max_length=2000)
    evidence: list[str] = Field(default_factory=list, max_length=20)
    target_files: list[str] = Field(default_factory=list, max_length=20)
    steps: list[str] = Field(default_factory=list, max_length=12)
    validation: list[str] = Field(default_factory=list, max_length=12)
    uncertainty: str = Field(default="Not yet confirmed by a patch and checks", max_length=1000)
    source: Literal["provisional", "agent"] = "provisional"


class Action(StrictModel):
    kind: Literal["list_files", "search_code", "read_file", "read_failure_log", "find_symbol", "find_references", "replace_text", "write_file", "run_tests", "get_diff", "update_plan", "rollback_patch", "finish"]
    reason: str = Field(default="", max_length=2000)
    path: str = Field(default="", max_length=400)
    query: str = Field(default="", max_length=1000)
    start_line: int = Field(default=1, ge=1)
    end_line: int = Field(default=160, ge=1)
    old: str = Field(default="", max_length=32000)
    new: str = Field(default="", max_length=32000)
    plan: RepairPlan | None = None


class TestResult(StrictModel):
    exit_code: int
    passed: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    output: str = ""
    seconds: float = 0
    timed_out: bool = False
    cancelled: bool = False
    report_valid: bool = False


class Change(StrictModel):
    path: str
    before_hash: str | None
    content: str


class FailureDiagnosis(StrictModel):
    error_type: str = "unknown"
    summary: str = ""
    category: Literal["code", "environment", "timeout", "unknown"] = "unknown"
    frames: list[dict] = Field(default_factory=list)
    suspected_files: list[str] = Field(default_factory=list)
    failed_tests: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    collection_error: bool = False
    stable: bool | None = None


class PatchAttempt(StrictModel):
    number: int
    parent_hash: str
    patch_hash: str
    plan_version: int
    changes: list[Change]
    diff: str
    results: dict[str, TestResult] = Field(default_factory=dict)
    feedback: dict = Field(default_factory=dict)


class ProviderAttempt(StrictModel):
    category: str
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    estimated: bool = False
    usage_unknown: bool = False
    created_at: float = Field(default_factory=now)


class Run(StrictModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    request: TaskRequest
    repository: Repository
    revision: str
    status: str = "queued"
    next_node: str = "prepare_workspace"
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)
    active_seconds: float = 0
    steps: int = 0
    patch_attempts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_usage: bool = False
    cost: float = 0
    messages: list[dict] = Field(default_factory=list)
    pending_action: Action | None = None
    baseline: TestResult | None = None
    verification: dict[str, TestResult] = Field(default_factory=dict)
    changes: list[Change] = Field(default_factory=list)
    diff: str = ""
    error: str | None = None
    report: str = ""
    image_id: str | None = None
    published_url: str | None = None
    schema_version: int = 2
    diagnosis: FailureDiagnosis | None = None
    context_refs: list[dict] = Field(default_factory=list)
    context_summary: dict = Field(default_factory=dict)
    plans: list[RepairPlan] = Field(default_factory=list)
    attempts: list[PatchAttempt] = Field(default_factory=list)
    feedback: dict = Field(default_factory=dict)
    provider_attempts: list[ProviderAttempt] = Field(default_factory=list)
    provider_error: str | None = None
    protocol_retries: int = 0
    provider_retries: int = 0
    next_retry_at: float | None = None
    pending_call_id: str | None = None
    active_patch_hash: str = "baseline"
    best_patch_hash: str | None = None
    no_progress: int = 0


FINAL_STATUSES = {"verified", "verification_failed", "not_reproduced", "environment_blocked", "budget_exhausted", "cancelled", "failed"}
