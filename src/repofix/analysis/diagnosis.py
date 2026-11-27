"""Extract cited evidence without guessing that all collection failures are infrastructure."""
from __future__ import annotations

import re

from ..domain.models import FailureDiagnosis, TestResult


def analyze_failure(result: TestResult, names: list[str], reported: str = "") -> FailureDiagnosis:
    text = result.output
    lines = text.splitlines()
    frames, evidence, suspected = [], [], []
    # Match Python tracebacks, pytest short frames and chained exceptions, preserving line references.
    for number, line in enumerate(lines, 1):
        match = re.search(r'(?:File "(?P<a>[^"\n]+\.py)", line (?P<b>\d+)|(?P<c>[\w./\\:-]+\.py):(?P<d>\d+))', line)
        if match:
            raw = (match.group("a") or match.group("c")).replace("\\", "/")
            candidates = [name for name in names if raw == name or raw.endswith("/" + name)]
            path = max(candidates, key=len) if candidates else raw
            project = bool(candidates)
            frames.append({"path": path, "line": int(match.group("b") or match.group("d")),
                           "project": project, "source": f"baseline-1.json:output:{number}"})
            if project and path not in suspected:
                suspected.append(path)
        if re.search(r"(?:Error|Exception|FAILED|Assertion|E\s+assert|ERROR collecting)", line):
            evidence.append(f"baseline-1.json:output:{number}: {line.strip()[:400]}")
    errors = re.findall(r"\b([A-Za-z_][A-Za-z_0-9]*(?:Error|Exception))\b", text)
    error_type = errors[-1] if errors else "test_failure" if result.failed else "unknown"
    category = "code" if result.failed or any(frame["project"] for frame in frames) else "unknown"
    if result.timed_out:
        category, error_type = "timeout", "Timeout"
    missing = re.search(r"No module named ['\"]([^'\"]+)", text)
    if missing:
        module = missing.group(1).split(".")[0]
        local = any(name.endswith("/" + module + ".py") or name.startswith(f"src/{module}/") or name.startswith(f"{module}/") for name in names)
        category = "code" if local else "environment"
    if "No module named pytest" in text or "executable file not found" in text:
        category = "environment"
    if "SyntaxError" in text and any(frame["project"] for frame in frames):
        category = "code"
    # Keep both beginning and end when logs contain many repeated frames.
    cited = list(dict.fromkeys(evidence))
    cited = cited[:12] + cited[-12:] if len(cited) > 24 else cited
    summary = f"{error_type}: {len(result.failed)} failing test identities; category={category}"
    if reported:
        summary += "; caller log retained separately as untrusted supplementary evidence"
    return FailureDiagnosis(error_type=error_type, summary=summary, category=category,
                            frames=frames[:80], suspected_files=suspected[:20],
                            failed_tests=result.failed[:80], evidence=cited,
                            collection_error="ERROR collecting" in text or result.exit_code == 2)
