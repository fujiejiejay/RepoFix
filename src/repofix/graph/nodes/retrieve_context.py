"""Build a bounded source neighborhood; source files are read, never imported."""
import json

from langgraph.runtime import Runtime

from ...analysis.context import retrieve_context as retrieve
from ...services.execution import Execution
from ..state import GraphState


def retrieve_context(state: GraphState, runtime: Runtime[Execution]) -> dict:
    ctx = runtime.context
    ctx.check()
    run = ctx.run
    # Reserve room for policy, plan, observations and completion inside the task token budget.
    remaining = run.request.budget.max_tokens - run.input_tokens - run.output_tokens
    if ctx.settings.retrieve:
        result = retrieve(ctx.workspace.work, run, max_chars=max(1000, min(18000, remaining // 2)))
    else:
        result = {"snippets": [], "files": [], "indexed_python_files": 0, "snippet_chars": 0,
                  "budget_chars": 0, "limitations": "Retrieval disabled (ablation)"}
    run.context_refs = [{k: v for k, v in item.items() if k != "content"} for item in result["snippets"]]
    run.context_summary = result
    ctx.artifact("context.json", json.dumps(result, ensure_ascii=False, indent=2))
    return ctx.checkpoint("plan_repair", "context_retrieved", {"references": run.context_refs})
