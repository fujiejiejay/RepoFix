"""Immutable baseline snapshots and source-only candidate patches."""
from __future__ import annotations

import difflib
import hashlib
import io
import re
import shutil
import subprocess
import tarfile
from pathlib import Path, PurePosixPath

from ..domain.models import Change, Repository

EXCLUDED = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".env", ".repofix"}


class PolicyError(ValueError):
    pass


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def files(root: Path) -> dict[str, bytes]:
    result = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in EXCLUDED or part.startswith(".env.") for part in relative.parts):
            continue
        if path.is_symlink():
            raise PolicyError("Symlinks are not supported in task snapshots")
        if path.is_file():
            if path.stat().st_size > 2_000_000:
                raise PolicyError("A source file exceeds the 2MB snapshot limit")
            result[relative.as_posix()] = path.read_bytes()
            if sum(map(len, result.values())) > 20_000_000:
                raise PolicyError("Snapshot exceeds 20MB")
    return result


def digest_tree(snapshot: dict[str, bytes]) -> str:
    """Digest a mapping already read from disk, avoiding a second full scan."""
    manifest = "\n".join(f"{name}:{digest(value)}" for name, value in snapshot.items())
    return digest(manifest.encode())


def fingerprint(root: Path) -> str:
    return digest_tree(files(root))


def test_modules(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    return [path.relative_to(root).as_posix() for path in sorted(root.rglob("*.py"))
            if path.is_file() and (path.name.startswith("test_") or path.name.endswith("_test.py"))]


def require_hidden_tests(path: str | None) -> Path:
    """Fail as a configuration problem, not as a silent zero-test verification."""
    if not path:
        raise PolicyError("Independent verification tests are required")
    root = Path(path)
    if not root.is_dir():
        raise PolicyError("Independent test directory is missing")
    if not test_modules(root):
        raise PolicyError("Independent test directory contains no test_*.py modules")
    return root


def resolve_revision(repo: Repository, revision: str | None) -> str:
    root = Path(repo.path)
    if repo.snapshot:
        if revision:
            raise PolicyError("Snapshot repositories do not accept Git revisions")
        return fingerprint(root)
    completed = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", f"{revision or 'HEAD'}^{{commit}}"], capture_output=True, text=True, timeout=15, check=True)
    resolved = completed.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", resolved):
        raise PolicyError("Expected a fixed SHA-1 Git commit")
    return resolved


def safe_path(root: Path, name: str) -> Path:
    pure = PurePosixPath(name)
    if not name or "\\" in name or ":" in name or pure.is_absolute() or ".." in pure.parts or any(part in EXCLUDED or part.startswith(".env.") for part in pure.parts):
        raise PolicyError("Expected a relative, non-hidden repository path")
    candidate = root.joinpath(*pure.parts)
    if not candidate.resolve().is_relative_to(root.resolve()):
        raise PolicyError("Path escapes workspace")
    if any(parent.is_symlink() for parent in [candidate, *candidate.parents] if parent.is_relative_to(root)):
        raise PolicyError("Symlinks are forbidden")
    return candidate


def writable(repo: Repository, name: str) -> bool:
    return name.endswith(".py") and any(name.startswith(prefix.rstrip("/") + "/") for prefix in repo.allowed_paths)


def copy_tree(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for name, content in files(source).items():
        target = safe_path(destination, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


class Workspace:
    def __init__(self, data_dir: Path, run_id: str):
        if not re.fullmatch(r"[a-f0-9]{32}", run_id):
            raise PolicyError("Invalid run ID")
        self.root = data_dir / "runs" / run_id
        self.base = self.root / "base"
        self.work = self.root / "work"
        self.root.mkdir(parents=True, exist_ok=True)
        self._base_snapshot: dict[str, bytes] | None = None

    def prepare(self, repo: Repository, revision: str) -> None:
        marker = self.root / "baseline.sha"
        if marker.exists():
            if marker.read_text() != fingerprint(self.base):
                raise PolicyError("Immutable baseline changed")
            return
        if self.base.exists():
            self.remove_owned(self.base)
        self.base.mkdir()
        if repo.snapshot:
            if fingerprint(Path(repo.path)) != revision:
                raise PolicyError("Source changed after task creation; create a new task")
            copy_tree(Path(repo.path), self.base)
        else:
            archive = self.root / "source.tar"
            with archive.open("wb") as handle:
                subprocess.run(["git", "-C", repo.path, "archive", "--format=tar", revision], stdout=handle, check=True, timeout=30)
            if archive.stat().st_size > 25_000_000:
                raise PolicyError("Git archive exceeds size limit")
            with tarfile.open(fileobj=io.BytesIO(archive.read_bytes())) as tar:
                for member in tar.getmembers():
                    if any(part in EXCLUDED or part.startswith(".env.") for part in PurePosixPath(member.name).parts):
                        continue
                    if member.isdir():
                        continue
                    if not member.isfile() or member.size > 2_000_000:
                        raise PolicyError("Archive contains unsupported entries")
                    target = safe_path(self.base, member.name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    stream = tar.extractfile(member)
                    if stream:
                        target.write_bytes(stream.read())
            archive.unlink()
        marker.write_text(fingerprint(self.base))
        self._base_snapshot = None
        if self.work.exists():
            self.remove_owned(self.work)
        copy_tree(self.base, self.work)

    def remove_owned(self, path: Path) -> None:
        resolved = path.resolve()
        if resolved == self.root.resolve() or not resolved.is_relative_to(self.root.resolve()):
            raise PolicyError("Cleanup target is outside this run")
        shutil.rmtree(resolved)

    def verified_base(self) -> dict[str, bytes]:
        """Read the immutable baseline once per worker process and verify it against the marker."""
        if self._base_snapshot is None:
            snapshot = files(self.base)
            if digest_tree(snapshot) != (self.root / "baseline.sha").read_text():
                raise PolicyError("Immutable baseline changed")
            self._base_snapshot = snapshot
        return self._base_snapshot

    def changes(self, repo: Repository) -> tuple[list[Change], str]:
        base = self.verified_base()
        after = files(self.work)
        changes, diffs = [], []
        for name in sorted(base.keys() | after.keys()):
            if base.get(name) == after.get(name):
                continue
            safe_path(self.work, name)
            if not writable(repo, name) or name not in after:
                raise PolicyError(f"Protected file changed or deleted: {name}")
            old = base.get(name, b"").decode("utf-8")
            new = after[name].decode("utf-8")
            changes.append(Change(path=name, before_hash=digest(base[name]) if name in base else None, content=new))
            diffs.extend(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True), fromfile=f"a/{name}" if name in base else "/dev/null", tofile=f"b/{name}"))
        if len(changes) > 10 or sum(len(change.content.encode()) for change in changes) > 64000:
            raise PolicyError("Candidate patch exceeds policy limits")
        return changes, "".join(diffs)

    def replay(self, changes: list[Change], repo: Repository, attempt: int) -> Path:
        target = self.root / f"verify-{attempt}"
        if target.exists():
            self.remove_owned(target)
        copy_tree(self.base, target)
        for change in changes:
            if not writable(repo, change.path):
                raise PolicyError("Patch replay attempted a protected path")
            path = safe_path(target, change.path)
            actual = digest(path.read_bytes()) if path.exists() else None
            if actual != change.before_hash:
                raise PolicyError("Patch base hash does not match")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(change.content, encoding="utf-8", newline="")
        return target

    def restore(self, changes: list[Change], repo: Repository) -> None:
        """Rebuild from immutable base; safe to repeat after an interrupted rollback."""
        base = self.verified_base()
        # Validate all snapshot contents BEFORE discarding current working files.
        for change in changes:
            if not writable(repo, change.path):
                raise PolicyError("Rollback attempted a protected path")
            safe_path(self.base, change.path)
            actual = digest(base[change.path]) if change.path in base else None
            if actual != change.before_hash:
                raise PolicyError("Rollback base hash does not match")
        if self.work.exists():
            self.remove_owned(self.work)
        copy_tree(self.base, self.work)
        for change in changes:
            path = safe_path(self.work, change.path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(change.content, encoding="utf-8", newline="")
        self.changes(repo)
