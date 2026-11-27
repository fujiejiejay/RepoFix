"""Code navigation, bounded edits and fresh-copy target tests."""
from __future__ import annotations

import ast
import json

from ..analysis.context import index_python
from ..domain.models import Action
from ..execution.workspace import PolicyError, files, safe_path, writable


def perform(ctx, action: Action) -> dict:
    workspace, repo = ctx.workspace, ctx.run.repository
    root = workspace.work
    if action.kind == "read_failure_log":
        if action.end_line < action.start_line or action.end_line - action.start_line > 250:
            raise PolicyError("Read at most 250 log lines in increasing order")
        text = ctx.run.request.failure_log if action.query == "reported" else (ctx.run.baseline.output if ctx.run.baseline else "")
        lines = text.splitlines()
        return {"source": "reported_log" if action.query == "reported" else "baseline-1.json:output",
                "total_lines": len(lines), "content": "\n".join(f"{i}: {line}" for i, line in enumerate(lines, 1)
                if action.start_line <= i <= action.end_line)[:16000]}
    if action.kind == "update_plan":
        if action.plan is None:
            raise PolicyError("update_plan requires a structured plan")
        if not action.plan.steps or not action.plan.evidence or not action.plan.validation or not action.plan.target_files:
            raise PolicyError("Plan requires evidence references, target files, steps and validation")
        for reference in action.plan.evidence:
            source = reference.split(":", 1)[0]
            if source in {"baseline-1.json", "baseline-2.json"}:
                continue
            if not safe_path(root, source).is_file():
                raise PolicyError("Plan evidence must cite existing repository files or baseline log artifacts")
        for name in action.plan.target_files:
            safe_path(root, name)
        plan = action.plan.model_copy(update={"version": len(ctx.run.plans) + 1, "source": "agent"})
        # Idempotent node replay: the exact same pending action must not create a second version.
        if ctx.run.plans and ctx.run.plans[-1].model_copy(update={"version": plan.version}).model_dump() == plan.model_dump():
            return {"plan": ctx.run.plans[-1].model_dump(), "status": "already_applied"}
        ctx.run.plans.append(plan)
        ctx.artifact(f"plan-{plan.version}.json", plan.model_dump_json(indent=2))
        return {"plan": plan.model_dump()}
    if action.kind == "rollback_patch":
        target = action.query or "best"
        if target == "best":
            target = ctx.run.best_patch_hash or "baseline"
        selected = next((item for item in ctx.run.attempts if item.patch_hash == target), None)
        if target != "baseline" and selected is None:
            raise PolicyError("Rollback requires baseline, best, or a recorded patch hash")
        workspace.restore(selected.changes if selected else [], repo)
        ctx.run.active_patch_hash = target
        ctx.run.changes, ctx.run.diff = workspace.changes(repo)
        return {"status": "restored", "patch_hash": target}
    if action.kind == "find_references":
        if not action.query or not action.query.isidentifier():
            raise PolicyError("find_references requires one Python symbol name")
        index = index_python(root)
        matches = [{"path": name, **item} for name, info in index.items()
                   for item in info["references"] if item["symbol"] == action.query]
        return {"references": matches[:80], "limitation": "Lexical AST references; dynamic dispatch is unresolved"}
    if action.kind == "list_files":
        return {"files": list(files(root))[:300]}
    if action.kind == "get_diff":
        changes, diff = workspace.changes(repo)
        return {"changed_files": [change.path for change in changes], "diff": diff[:16000]}
    if action.kind in {"read_file", "replace_text", "write_file"}:
        path = safe_path(root, action.path)
        if action.kind == "read_file":
            if action.end_line < action.start_line or action.end_line - action.start_line > 250:
                raise PolicyError("Read at most 250 lines in increasing order")
            lines = path.read_text(encoding="utf-8").splitlines()
            return {"path": action.path, "content": "\n".join(f"{i + 1}: {line}" for i, line in enumerate(lines) if action.start_line <= i + 1 <= action.end_line)[:16000]}
        if not writable(repo, action.path):
            raise PolicyError("Edits are restricted to configured Python source directories")
        if getattr(ctx.provider, "requires_plan", False) and (not ctx.run.plans or ctx.run.plans[-1].source != "agent"):
            raise PolicyError("Confirm a cited repair plan using update_plan before editing source")
        if getattr(ctx.provider, "requires_plan", False) and action.path not in ctx.run.plans[-1].target_files:
            raise PolicyError("Update the repair plan target_files before editing an additional source file")
        if action.kind == "write_file":
            if path.exists():
                if path.read_text(encoding="utf-8") == action.new:
                    return {"status": "already_applied"}
                raise PolicyError("write_file only creates new files")
            text = action.new
        else:
            text = path.read_text(encoding="utf-8")
            if not action.old:
                raise PolicyError("replace_text requires non-empty old text")
            if text.count(action.old) != 1:
                if action.new and action.new in text and action.old not in text:
                    return {"status": "already_applied"}
                raise PolicyError("Old text must match exactly once; read the file again")
            text = text.replace(action.old, action.new, 1)
        ast.parse(text, filename=action.path)
        if len(text.encode()) > 64000:
            raise PolicyError("Edited source file exceeds 64KB")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
        return {"status": "applied", "path": action.path}
    if action.kind in {"search_code", "find_symbol"}:
        matches = []
        if not action.query:
            raise PolicyError("A non-empty query is required")
        for name, raw in files(root).items():
            if not name.endswith((".py", ".md", ".toml", ".txt", ".yaml", ".yml")):
                continue
            text = raw.decode("utf-8", errors="replace")
            if action.kind == "find_symbol" and name.endswith(".py"):
                try:
                    for node in ast.walk(ast.parse(text)):
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and action.query in node.name:
                            matches.append({"path": name, "line": node.lineno, "symbol": node.name})
                except SyntaxError:
                    continue
            elif action.kind == "search_code":
                matches.extend({"path": name, "line": i, "text": line[:300]} for i, line in enumerate(text.splitlines(), 1) if action.query.casefold() in line.casefold())
            if len(matches) >= 80:
                break
        return {"matches": matches[:80]}
    if action.kind == "run_tests":
        result = ctx.test(root, repo.target_tests)
        ctx.artifact(f"tool-test-{ctx.run.steps}.json", result.model_dump_json(indent=2))
        return result.model_dump()
    raise PolicyError("Unknown or non-executable action")


def observation_text(result: dict) -> str:
    text = json.dumps(result, ensure_ascii=False)
    if len(text) <= 18000:
        return text
    # Preserve valid JSON even when an observation is large.
    return json.dumps({"truncated": True, "excerpt": text[:8500] + "\n[...]\n" + text[-8500:]}, ensure_ascii=False)
