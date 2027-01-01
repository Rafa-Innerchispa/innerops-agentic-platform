#!/usr/bin/env python3
"""Certify ChatGPT governed catalog (unit-level, no OAuth/network)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST = ROOT / "tests" / "test_chatgpt_governed_product_catalog.py"


def main() -> int:
    cmd = [sys.executable, "-m", "unittest", "tests.test_chatgpt_governed_product_catalog", "-q"]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    receipt = {
        "ok": proc.returncode == 0,
        "task_id": "ops_c8e634c68282",
        "certification": "chatgpt_governed_product_catalog",
        "unittest_exit": proc.returncode,
        "stdout_tail": (proc.stdout or "")[-2000:],
        "stderr_tail": (proc.stderr or "")[-2000:],
    }
    print(json.dumps(receipt, indent=2))
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())