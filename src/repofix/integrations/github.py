"""Verified CI events and idempotent draft PR publishing using GitHub REST APIs."""
from __future__ import annotations

import hashlib
import hmac
import io
import re
import zipfile

import httpx

from ..domain.models import Run, TaskRequest
from ..execution.workspace import PolicyError


def validate_signature(body: bytes, signature: str, secret: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return bool(secret) and hmac.compare_digest(signature, expected)


class GitHub:
    def __init__(self, token: str, client: httpx.Client | None = None):
        self.token = token
        self.client = client

    def request(self, method: str, path: str, **kwargs):
        if not self.token:
            raise PolicyError("Configure REPOFIX_GITHUB_TOKEN on the control plane")
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.client:
            response = self.client.request(method, "https://api.github.com" + path, headers=headers, **kwargs)
        else:
            with httpx.Client(trust_env=False, timeout=30, follow_redirects=True) as client:
                response = client.request(method, "https://api.github.com" + path, headers=headers, **kwargs)
        if response.status_code >= 400:
            raise PolicyError(f"GitHub returned HTTP {response.status_code}")
        return response

    def failure_logs(self, name: str, run_id: int) -> str:
        response = self.request("GET", f"/repos/{name}/actions/runs/{run_id}/logs")
        if len(response.content) > 6_000_000:
            raise PolicyError("CI log archive exceeds limit")
        chunks = []
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            for entry in archive.infolist():
                if entry.file_size > 1_000_000 or sum(len(chunk) for chunk in chunks) > 32000:
                    continue
                if not entry.is_dir():
                    chunks.append(archive.read(entry).decode("utf-8", errors="replace")[-8000:])
        text = "\n".join(chunks)[-32000:]
        return re.sub(r"(?i)(token|password|api[_-]?key)(\s*[=:]\s*)\S+", r"\1\2[REDACTED]", text)

    def publish(self, run: Run) -> str:
        name = run.repository.github or ""
        if run.status != "verified" or run.repository.snapshot or not re.fullmatch(r"[\w.-]+/[\w.-]+", name):
            raise PolicyError("Publishing requires a verified Git-backed registered GitHub repository")
        prefix = f"/repos/{name}"
        branch = "repofix/" + run.id
        existing = self.request("GET", prefix + "/pulls", params={"state": "all", "head": f"{name.split('/')[0]}:{branch}"}).json()
        if existing:
            return existing[0]["html_url"]
        repo = self.request("GET", prefix).json()
        base_branch = repo["default_branch"]
        head = self.request("GET", prefix + f"/git/ref/heads/{base_branch}").json()["object"]["sha"]
        if head != run.revision:
            raise PolicyError("Default branch advanced since verification; create a fresh repair task")
        commit = self.request("GET", prefix + f"/git/commits/{run.revision}").json()
        tree = []
        for change in run.changes:
            blob = self.request("POST", prefix + "/git/blobs", json={"content": change.content, "encoding": "utf-8"}).json()
            tree.append({"path": change.path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        tree_sha = self.request("POST", prefix + "/git/trees", json={"base_tree": commit["tree"]["sha"], "tree": tree}).json()["sha"]
        commit_sha = self.request("POST", prefix + "/git/commits", json={"message": "fix: verified RepoFix candidate", "tree": tree_sha, "parents": [run.revision]}).json()["sha"]
        # Check first, then create. A duplicate create is retriable by checking again.
        try:
            reference = self.request("GET", prefix + f"/git/ref/heads/{branch}").json()
            prior = self.request("GET", prefix + "/git/commits/" + reference["object"]["sha"]).json()
            if prior["tree"]["sha"] != tree_sha or [parent["sha"] for parent in prior["parents"]] != [run.revision]:
                raise PolicyError("Existing repair branch does not contain the verified candidate")
        except PolicyError as error:
            if "HTTP 404" not in str(error):
                raise
            self.request("POST", prefix + "/git/refs", json={"ref": f"refs/heads/{branch}", "sha": commit_sha})
        return self.request("POST", prefix + "/pulls", json={"title": "fix: CI repair candidate", "head": branch, "base": base_branch, "draft": True, "body": run.report[:50000]}).json()["html_url"]


def event_request(payload: dict, repositories: dict) -> TaskRequest | None:
    if payload.get("action") != "completed":
        return None
    workflow = payload.get("workflow_run", {})
    if workflow.get("conclusion") != "failure":
        return None
    name = payload.get("repository", {}).get("full_name")
    # Verification and publishing are pinned to the default branch; branch CI cannot become a draft PR.
    default_branch = payload.get("repository", {}).get("default_branch")
    head_branch = workflow.get("head_branch")
    if default_branch and head_branch and head_branch != default_branch:
        return None
    if workflow.get("head_repository", {}).get("full_name") != name:
        raise PolicyError("Only registered first-party CI runs are accepted")
    matching = [key for key, repo in repositories.items() if repo.github == name and not repo.snapshot]
    if len(matching) != 1:
        raise PolicyError("CI repository is not uniquely registered")
    sha = workflow.get("head_sha", "")
    return TaskRequest(repository=matching[0], revision=sha, issue=f"Repair the reproducible Python test failure from CI run {workflow.get('id')}. Preserve existing behavior and protected tests.")
