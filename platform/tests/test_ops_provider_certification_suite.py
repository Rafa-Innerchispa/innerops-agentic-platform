"""Dry-run plan for unified provider certification suite."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]


def _load_suite():
    script = PLATFORM / "scripts" / "ops_provider_certification_suite.py"
    spec = importlib.util.spec_from_file_location("ops_provider_certification_suite", script)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_certification_suite_dry_run_plan() -> None:
    mod = _load_suite()
    with __import__("unittest.mock").mock.patch.object(
        sys,
        "argv",
        [
            "ops_provider_certification_suite.py",
            "--dry-run",
            "--providers",
            "cursor,codex,antigravity",
            "--readonly-count",
            "3",
        ],
    ):
        rc = mod.main()
    assert rc == 0


def test_certification_suite_cli_dry_run() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            str(PLATFORM / "scripts" / "ops_provider_certification_suite.py"),
            "--dry-run",
        ],
        cwd=str(PLATFORM),
        env={**dict(__import__("os").environ), "PYTHONPATH": str(PLATFORM)},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0
    body = json.loads(proc.stdout)
    assert body.get("schema") == "inneros.provider_certification.v1"
    assert body.get("dry_run") is True