import json

import pytest

from repofix.analysis.context import compact_messages, index_python, retrieve_context
from repofix.analysis.diagnosis import analyze_failure
from repofix.domain.models import Repository, Run, TaskRequest, TestResult as Result


@pytest.mark.parametrize("error,category", [("AssertionError: wrong", "code"), ("TypeError: wrong", "code"),
                                           ("SyntaxError: invalid syntax", "code"), ("ImportError: missing name", "code")])
def test_cited_project_errors(error, category):
    result = Result(exit_code=2, output=f'ERROR collecting tests/test_a.py\n  File "/workspace/src/pkg/a.py", line 8\n{error}')
    diagnosis = analyze_failure(result, ["src/pkg/a.py", "tests/test_a.py"])
    assert diagnosis.category == category and diagnosis.collection_error
    assert diagnosis.suspected_files == ["src/pkg/a.py"]
    assert diagnosis.frames[0]["line"] == 8
    assert "baseline-1.json:output:" in diagnosis.evidence[-1]


def test_external_dependency_and_timeout_are_not_source_fixes():
    result = Result(exit_code=2, output="ModuleNotFoundError: No module named 'missing_vendor'")
    assert analyze_failure(result, ["src/pkg/a.py"]).category == "environment"
    assert analyze_failure(Result(exit_code=-1, timed_out=True), []).category == "timeout"
    assert analyze_failure(Result(exit_code=2, output="collection failed"), []).category == "unknown"


def test_long_log_keeps_exception_evidence_from_beginning_and_end():
    text = "AssertionError: original root cause\n" + "noise\n" * 10000 + "TypeError: final symptom\n"
    diagnosis = analyze_failure(Result(exit_code=1, output=text), [])
    assert any("original root cause" in item for item in diagnosis.evidence)
    assert any("final symptom" in item for item in diagnosis.evidence)


def test_ast_neighborhood_and_snippet_budget(tmp_path):
    (tmp_path / "src/pkg").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src/pkg/a.py").write_text("from .b import normalize\ndef slug(s):\n    return normalize(s)\n")
    (tmp_path / "src/pkg/b.py").write_text("def normalize(s):\n    return s.strip()\n")
    (tmp_path / "tests/test_slug.py").write_text("from pkg.a import slug\ndef test_slug():\n    assert slug(' x ') == 'x'\n")
    run = Run(request=TaskRequest(repository="fixture", issue="Fix slug"),
              repository=Repository(path=str(tmp_path), target_tests=["tests/test_slug.py"]), revision="a" * 40)
    run.diagnosis = analyze_failure(Result(exit_code=1, output="src/pkg/a.py:3: AssertionError"), ["src/pkg/a.py"])
    result = retrieve_context(tmp_path, run, 3000)
    assert {item["path"] for item in result["snippets"]} == {"src/pkg/a.py", "src/pkg/b.py", "tests/test_slug.py"}
    assert result["snippet_chars"] <= 3000
    assert "pkg.b" in index_python(tmp_path)["src/pkg/a.py"]["imports"]
    assert any(item["symbol"] == "normalize" for item in index_python(tmp_path)["src/pkg/a.py"]["references"])


def test_compaction_preserves_call_result_pair_and_progress_count(tmp_path):
    run = Run(request=TaskRequest(repository="fixture", issue="Fix"),
              repository=Repository(path=str(tmp_path), target_tests=["tests"]), revision="a" * 40)
    run.messages = [{"role": "system", "content": "policy"}, {"role": "user", "content": "initial"}]
    for i in range(8):
        run.messages.extend([{"role": "assistant", "tool_calls": [{"id": str(i)}]},
                             {"role": "tool", "tool_call_id": str(i), "content": "x" * 3000}])
    run.steps = 8
    compact_messages(run, 5000)
    assert len(run.messages) == 4
    assert run.messages[-2]["tool_calls"][0]["id"] == run.messages[-1]["tool_call_id"]
    assert json.loads(run.messages[1]["content"])["compacted_tool_steps"] == 7
