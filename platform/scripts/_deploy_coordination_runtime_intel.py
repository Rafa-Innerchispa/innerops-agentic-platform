#!/usr/bin/env python3
"""One-shot: close coordination OPS with pytest evidence (run on Intel with venv)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
_DEFAULT_INTEL_WORKTREE = (
    "/home/rlopez/inneros/inneros_core/var/local_execution/worktrees/"
    "Rafa-Innerchispa__innerops-agentic-platform/cursor__resilience-langgraph-20261221"
)
_REPO_ROOT = Path(os.environ.get("INNEROS_REPO_ROOT") or str(PLATFORM.parent))
if not (_REPO_ROOT / ".git").is_dir() and os.environ.get("INNEROS_REPO_ROOT") is None:
    _REPO_ROOT = Path(_DEFAULT_INTEL_WORKTREE)


def _git_head_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(_REPO_ROOT), "rev-parse", "HEAD"],
            text=True,
        ).strip()
    except Exception:
        return os.environ.get("INNEROS_DEPLOY_SHA", "unknown")


def _run_pytest() -> dict:
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/test_ops_durable_review_loop.py",
        "tests/test_temporal_ops_engine.py",
        "tests/test_ops_intel_supervisor.py",
        "tests/test_ops_independent_reviewer.py",
        "tests/test_ops_remediation_agent.py",
        "tests/test_ops_task_review_cycle.py",
        "tests/test_capability_gateway_studio_creatorcore.py",
        "tests/test_capability_gateway_ops_supervisor.py",
        "tests/test_studio_gpu_arbiter.py",
        "-q",
        "--tb=no",
    ]
    proc = subprocess.run(cmd, cwd=PLATFORM, capture_output=True, text=True, timeout=600)
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "stdout_tail": (proc.stdout or "")[-4000:],
        "stderr_tail": (proc.stderr or "")[-2000:],
    }


def _main() -> int:
    from inneros_core_runtime import ops_lifecycle as ol
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    test_results = _run_pytest()
    evidence = {
        "test_results": test_results,
        "commit_sha": _git_head_sha(),
        "deploy_note": "coordination_runtime_full_sync_20261221",
    }

    db = mongo_store.get_db()
    targets = list(
        db[OPS_TASKS_COL].find(
            {
                "task_id": {
                    "$in": [
                        "ops_401ee72cac99",
                        "ops_3d72a497fe48",
                        "ops_bdac6c9876f4",
                    ]
                }
            },
            {"_id": 0, "task_id": 1, "status": 1},
        )
    )

    report = {"pytest": test_results, "tasks": []}
    for spec in targets:
        tid = spec["task_id"]
        task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
        if not task:
            report["tasks"].append({"task_id": tid, "action": "missing"})
            continue
        status = str(task.get("status") or "")
        entry = {"task_id": tid, "status_before": status}

        if status in ("failed", "in_progress") and task.get("candidate_evidence"):
            from inneros_core_runtime import racb_protocol as racb

            tr = racb.build_transition(
                current_status=status,
                target_status="verification",
                actor="cursor_deploy",
                current_revision=int(task.get("revision") or 0),
                evidence={**evidence, "promoted_by": "deploy_coordination_runtime"},
            )
            if tr.get("ok"):
                db[OPS_TASKS_COL].update_one(
                    {"task_id": tid, "revision": int(task.get("revision") or 0)},
                    {"$set": tr["update"]},
                )
                status = "verification"
                entry["promoted_to_verification"] = True

        if status == "verification" and test_results.get("ok"):
            fin = ol.finalize_verification_to_completed(
                tid,
                actor="cursor_deploy",
                evidence=evidence,
            )
            entry["finalize"] = fin
        elif status == "completed":
            entry["action"] = "already_completed"
        else:
            entry["action"] = "no_close_status"
        report["tasks"].append(entry)

    print(json.dumps(report, indent=2, default=str))
    return 0 if test_results.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(_main())