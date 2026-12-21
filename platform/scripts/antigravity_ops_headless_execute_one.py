#!/usr/bin/env python3
"""Versioned Antigravity headless worker — bounded canary or fail-closed block."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inneros_core_runtime import interactive_provider_bounded_executor as ipbe
from inneros_core_runtime import interactive_ops_runner as ior
from inneros_core_runtime import ops_completion_policy as ocp
from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from raphiia_openai import mongo_store


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("task_id")
    args = parser.parse_args()
    tid = args.task_id.strip()
    task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task:
        print(json.dumps({"ok": False, "error": "task_not_found", "task_id": tid}))
        return 2
    token = str(task.get("claim_token") or "").strip()
    if not token:
        print(json.dumps({"ok": False, "error": "claim_token_required", "task_id": tid}))
        return 2

    from inneros_core_runtime import ops_deploy_execution_pause as odep

    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    repo_optional = bool(payload.get("repo_optional")) or payload.get("worktree_required") is False
    task_class = str(task.get("task_class") or "").lower()
    skip_worktree = repo_optional or task_class in {"operational", "business_ops", "verification"}

    if odep.owner_autonomous_dispatch_unlocked(task) and not ipbe.is_innocuous_canary_task(task, "antigravity"):
        wt = str(task.get("worktree") or task.get("local_worktree") or "").strip()
        if wt or skip_worktree:
            result = ipbe.execute_claimed_task(tid, "antigravity")
            print(json.dumps(result, default=str))
            return 0 if result.get("ok") else 1
        stay = {
            "ok": False,
            "error": "worktree_required_for_autonomous_antigravity",
            "task_id": tid,
            "hint": "Set repo on ops task and reclaim so claim creates worktree before headless spawn.",
        }
        now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
        db = mongo_store.get_db()
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {
                "$set": {
                    "headless_spawn_last": {**stay, "at": now},
                    "status": "claimed",
                    "lifecycle_repair": "headless_blocked_missing_worktree",
                    "updated_at": now,
                },
                "$unset": {
                    "headless_execution_pid": "",
                    "headless_execution_host": "",
                    "headless_execution_started_at": "",
                },
            },
        )
        print(json.dumps(stay, default=str))
        return 2

    if ipbe.is_innocuous_canary_task(task, "antigravity"):
        from inneros_core_runtime.ops_headless_execution_policy import headless_denial
        denied = headless_denial(task, provider="antigravity", check_budget=False)
        if denied:
            print(json.dumps({"ok": False, "error": denied, "task_id": tid}))
            return 2
        result = ipbe.execute_claimed_task(tid, "antigravity")
        print(json.dumps(result, default=str))
        return 0 if result.get("ok") else 1

    blocked = {
        "ok": False,
        "error": "antigravity_headless_requires_bounded_executor",
        "task_id": tid,
        "hint": (
            "Do not complete from Gemini text-only API. Use innocuous canary with "
            "docs/ANTIGRAVITY_CANARY.md or bounded tools + receipts."
        ),
        "policy": "ops_completion_policy_v2_fail_closed",
        "bounded_executor_plan": {
            "status": "BLOCKED_PENDING_BOUNDED_EXECUTOR",
            "required_steps": [
                "claim_with_worktree_and_git_baseline_sha",
                "temporal_bounded_executor_or_cursor_headless_with_real_tests",
                "committed_objective_receipt(worktree, baseline)",
                "complete_ops_task with test_results.exit_code from runner",
            ],
            "reference_runner": "platform/scripts/cursor_ops_headless_execute_one.py",
        },
    }
    if ocp.is_text_only_headless_evidence({"headless_primary": "antigravity_gemini_api"}):
        out = ior.complete_ops_task(
            "antigravity",
            tid,
            claim_token=token,
            status="blocked",
            evidence={
                "notes": "antigravity_ops_headless_execute_one_fail_closed",
                "headless_primary": "antigravity_gemini_api",
                "blocked_reason": blocked["error"],
            },
        )
        print(json.dumps({**blocked, "complete": out}, default=str))
        return 1
    out = ior.complete_ops_task(
        "antigravity",
        tid,
        claim_token=token,
        status="blocked",
        evidence={
            "notes": "antigravity_ops_headless_execute_one_fail_closed",
            "blocked_reason": blocked["error"],
            "headless_primary": "antigravity_bounded_executor",
        },
    )
    print(json.dumps({**blocked, "complete": out}, default=str))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
