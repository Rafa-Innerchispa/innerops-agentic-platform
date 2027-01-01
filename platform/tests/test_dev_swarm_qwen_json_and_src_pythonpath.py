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
