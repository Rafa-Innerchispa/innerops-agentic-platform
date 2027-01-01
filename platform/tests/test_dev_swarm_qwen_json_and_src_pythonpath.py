"""Tests for Qwen3 JSON recovery in Dev Swarm and src/ PYTHONPATH in Local Execution Plane."""
from __future__ import annotations

from pathlib import Path

from inneros_core_runtime import dev_swarm_scheduler as dss
from inneros_core_runtime import local_execution_plane as lep


def test_fanout_parse_strips_think_blocks_and_recovers_fenced_json_with_regex_escapes() -> None:
    raw = """<think>
Let's plan this: {"draft": "ignore me with unbalanced quote}
</think>
Here is the implementation:
```json
{
  "summary": "Add synthetic health parser",
  "files": [
    {
      "path": "src/health_os/parser.py",
      "content": "import re\\nPAT = re.compile(r'\\d+\\.\\s+\\w+')\\n"
    }
  ]
}
```"""
    parsed = dss._fanout_parse_model_json(raw)
    assert parsed is not None
    assert parsed["summary"] == "Add synthetic health parser"
    assert len(parsed["files"]) == 1
    assert parsed["files"][0]["path"] == "src/health_os/parser.py"
    assert r"\d+" in parsed["files"][0]["content"]


def test_fanout_parse_recovers_triple_quoted_python_containing_braces() -> None:
    raw = '''```json
{
  "summary": "Add dict helper",
  "files": [
    {
      "path": "src/health_os/core.py",
      "content": """def build():
    return {"ok": True, "items": [1, 2]}
"""
    }
  ]
}
```'''
    parsed = dss._fanout_parse_model_json(raw)
    assert parsed is not None
    assert parsed["files"][0]["path"] == "src/health_os/core.py"
    assert '{"ok": True' in parsed["files"][0]["content"]


def test_lep_run_adds_src_directory_to_pythonpath_for_src_layout_repos(tmp_path: Path) -> None:
    pkg = tmp_path / "src" / "sample_pkg"
    tests = tmp_path / "tests"
    pkg.mkdir(parents=True)
    tests.mkdir(parents=True)
    (pkg / "__init__.py").write_text("VALUE = 42\n", encoding="utf-8")
    (tests / "test_sample.py").write_text(
        "import unittest\nfrom sample_pkg import VALUE\n\n"
        "class T(unittest.TestCase):\n    def test_val(self): self.assertEqual(VALUE, 42)\n",
        encoding="utf-8",
    )
    res = lep._run(["python3", "-m", "unittest", "discover", "-s", "tests", "-v"], tmp_path)
    assert res["ok"] is True, res
    assert res["returncode"] == 0


def test_effective_model_output_max_tokens_preserves_floor_and_expands_budget(monkeypatch) -> None:
    monkeypatch.delenv("DEV_SWARM_MODEL_MAX_TOKENS", raising=False)
    assert dss.MODEL_OUTPUT_MAX_TOKENS == 1536
    assert dss._effective_model_output_max_tokens() == 3072
    monkeypatch.setenv("DEV_SWARM_MODEL_MAX_TOKENS", "500")
    assert dss._effective_model_output_max_tokens() == 1536
    monkeypatch.setenv("DEV_SWARM_MODEL_MAX_TOKENS", "99999")
    assert dss._effective_model_output_max_tokens() == 4096


def test_build_repair_prompt_includes_repo_objective_and_path_contract() -> None:
    prompt = dss._build_repair_prompt(
        task_id="ops_ce93759f7dbc",
        repo="Rafa-Innerchispa/health-os",
        objective="Implement synthetic-only Health OS document vault",
        path_contract="Return repo-relative file paths under src/ or tests/.",
        repair_instructions="Return valid JSON.",
        architecture_context="RELEVANT EXISTING PATHS:\nsrc/health_os/__init__.py",
    )
    assert "Rafa-Innerchispa/health-os" in prompt
    assert "Implement synthetic-only Health OS document vault" in prompt
    assert "Return repo-relative file paths under src/ or tests/." in prompt
    assert "src/health_os/__init__.py" in prompt

