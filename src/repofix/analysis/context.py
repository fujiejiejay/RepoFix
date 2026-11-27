"""AST index and bounded, cited snippets; never execute repository imports."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from ..domain.models import Run
from ..execution.workspace import files


def index_python(root: Path) -> dict[str, dict]:
    index = {}
    for name, raw in files(root).items():
        if not name.endswith(".py"):
            continue
        text = raw.decode("utf-8", errors="replace")
        info = {"text": text, "definitions": [], "imports": [], "references": []}
        try:
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    info["definitions"].append({"symbol": node.name, "line": node.lineno, "end": node.end_lineno})
                elif isinstance(node, ast.Import):
                    info["imports"].extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    # Store module and imported symbol, including relative imports.
                    module = node.module or ""
                    if node.level:
                        parts = name.removeprefix("src/").removesuffix(".py").split("/")[:-1]
                        module = ".".join(parts[:len(parts) - node.level + 1] + ([module] if module else []))
                    info["imports"].append(module)
                    info["imports"].extend(f"{module}.{alias.name}".strip(".") for alias in node.names)
                elif isinstance(node, ast.Name):
                    info["references"].append({"symbol": node.id, "line": node.lineno})
                elif isinstance(node, ast.Attribute):
                    info["references"].append({"symbol": node.attr, "line": node.lineno})
        except SyntaxError:
            info["syntax_error"] = True
        index[name] = info
    return index


def retrieve_context(root: Path, run: Run, max_chars: int = 18000) -> dict:
    index = index_python(root)
    diagnosis = run.diagnosis
    seeds = set(diagnosis.suspected_files if diagnosis else [])
    tokens = set(re.findall(r"[A-Za-z_]\w{2,}", run.request.issue))
    scores = {name: (100 if name in seeds else 0) for name in index}
    for name, info in index.items():
        if any(selector.split("::")[0] == name or name.startswith(selector.rstrip("/") + "/") for selector in run.repository.target_tests):
            scores[name] += 65
        scores[name] += min(20, len(tokens & {item["symbol"] for item in info["definitions"]}) * 5)
    modules = {name: name.removeprefix("src/").removesuffix(".py").replace("/", ".").removesuffix(".__init__") for name in index}
    primary = {name for name, score in scores.items() if score >= 65}
    # Two bounded hops include callees/dependencies and callers/tests.
    for _ in range(2):
        additions = set()
        for name, info in index.items():
            for other in primary:
                if other == name:
                    continue
                related = (any(value == modules[other] or value.startswith(modules[other] + ".") for value in info["imports"]) or
                           any(value == modules[name] or value.startswith(modules[name] + ".") for value in index[other]["imports"]))
                if related:
                    scores[name] += 20
                    additions.add(name)
                    break
        primary |= additions
    snippets, remaining = [], max_chars
    for name in sorted(index, key=lambda name: (-scores[name], name))[:12]:
        if remaining < 300:
            break
        info = index[name]
        lines = info["text"].splitlines()
        anchors = [frame["line"] for frame in (diagnosis.frames if diagnosis else []) if frame["path"] == name]
        anchors += [item["line"] for item in info["definitions"] if item["symbol"] in tokens]
        anchor = anchors[0] if anchors else 1
        start = max(1, anchor - 15)
        end = min(len(lines), start + 89)
        body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, end + 1))
        body = body[:min(4500, max(0, remaining - len(name) - 250))]
        end = start + max(0, len(body.splitlines()) - 1)
        item = {"path": name, "start_line": start, "end_line": end, "score": scores[name],
                "source": f"{name}:{start}", "content": body}
        size = len(json.dumps(item, ensure_ascii=False))
        if size > remaining:
            continue
        snippets.append(item)
        remaining -= size
    return {"snippets": snippets, "files": list(index)[:250], "indexed_python_files": len(index),
            "snippet_chars": max_chars - remaining, "budget_chars": max_chars,
            "limitations": "Static import/reference neighborhood; dynamic dispatch is not resolved"}


def compact_messages(run: Run, max_chars: int = 32000) -> None:
    """Drop only complete old exchanges. A tool result never outlives its assistant call."""
    if len(json.dumps(run.messages, ensure_ascii=False)) <= max_chars or len(run.messages) < 5:
        return
    # Last complete exchange plus current feedback; system and regenerated evidence summary survive.
    last_assistant = max((i for i, msg in enumerate(run.messages) if msg.get("role") == "assistant"), default=len(run.messages))
    tail = run.messages[last_assistant:]
    retained = sum(msg.get("role") == "assistant" for msg in tail)
    summary = {"compacted_tool_steps": run.steps - retained,
               "issue": run.request.issue[:4000], "diagnosis": run.diagnosis.model_dump() if run.diagnosis else None,
               "plan": run.plans[-1].model_dump() if run.plans else None,
               "context_refs": run.context_refs[:12], "feedback": run.feedback,
               "active_patch_hash": run.active_patch_hash,
               "attempts": [{"hash": a.patch_hash, "feedback": a.feedback} for a in run.attempts],
               "note": "Older complete exchanges archived in durable events/artifacts. Read files again if needed."}
    run.messages = [run.messages[0], {"role": "user", "content": json.dumps(summary, ensure_ascii=False)}, *tail]
