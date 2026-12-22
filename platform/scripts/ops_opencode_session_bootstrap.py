#!/usr/bin/env python3
"""Bootstrap OpenCode session per OPS task_id: worktree + session id + URLs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REPO = "Rafa-Innerchispa/innerops-agentic-platform"
DEFAULT_BASE = os.getenv("OPENCODE_OPS_BASE_BRANCH", "origin/main")


def _safe_task_id(task_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]", "_", task_id)[:64]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-id", required=True)
    ap.add_argument("--correlation-id", default="")
    ap.add_argument("--base-branch", default=DEFAULT_BASE)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    from inneros_core_runtime import local_execution_plane as lep

    task_id = args.task_id.strip()
    corr = (args.correlation_id or task_id).strip()
    # Align with OPS/Cursor worktree policy (cursor/<task_suffix>).
    suffix = task_id.replace("ops_", "", 1) if task_id.startswith("ops_") else task_id
    branch = f"cursor/{_safe_task_id(suffix)}"
    idem = hashlib.sha256(f"opencode-session:{task_id}".encode()).hexdigest()[:24]

    wt = lep.create_worktree(
        REPO,
        args.base_branch.replace("origin/", ""),
        branch,
        "opencode",
        task_id,
        corr,
        idem,
    )
    opencode_url = os.getenv("INNEROS_OPENCODE_UPSTREAM", "http://127.0.0.1:8787")
    proxy_host = os.getenv("INNEROS_OPENCODE_PROXY_BIND", "192.168.1.4")
    proxy_port = os.getenv("INNEROS_OPENCODE_PROXY_PORT", "8788")
    session_id = _safe_task_id(task_id)

    out = {
        "ok": bool(wt.get("ok")),
        "task_id": task_id,
        "work_branch": branch,
        "worktree": wt.get("worktree"),
        "worktree_result": wt,
        "opencode_session_id": session_id,
        "opencode_cli": (
            f"opencode --session {session_id} --server {opencode_url} "
            f"{wt.get('worktree') or '.'}"
        ),
        "private_ui_loopback": opencode_url,
        "private_ui_lan": f"http://{proxy_host}:{proxy_port}",
        "checkpoints": "opencode snapshots enabled in global config",
    }
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print(json.dumps(out, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())