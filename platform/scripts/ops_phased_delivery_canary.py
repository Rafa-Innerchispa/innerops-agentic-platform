#!/usr/bin/env python3
"""Canary: compound OPS → verify ok + uncommitted code → terminal partial + owner fields."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def main() -> int:
    if os.getenv("INNEROS_OPS_SYNTHETIC_CANARY_AUTH", "").strip().lower() not in {
        "1",
        "true",
        "yes",
        "on",
    }:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "set INNEROS_OPS_SYNTHETIC_CANARY_AUTH=1 for canary (no owner WhatsApp poll)",
                }
            )
        )
        return 2

    from inneros_core_runtime import coordination_live as cl
    from inneros_core_runtime import interactive_ops_runner as ior
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    corr = f"phased-partial-canary-{uuid.uuid4().hex[:10]}"
    created = cl.create_ops_task(
        assignee="antigravity",
        title="[phased_canary] code + verify (media pending)",
        correlation_id=corr,
        repo="Rafa-Innerchispa/innerops-agentic-platform",
        objective=(
            "Implement a tiny doc change and run pytest; video render is out of scope for this canary. "
            "Do not require Devpost publish."
        ),
        task_class="coding",
        execution_lane="antigravity_interactive",
        preferred_provider="antigravity",
        payload={
            "synthetic_canary": True,
            "synthetic_canary_issuer": "ops_phased_delivery_canary",
            "delivery_phases": ["code", "verify", "media"],
            "suppress_owner_whatsapp_auth": True,
            "owner_authorization_channel": "synthetic_canary",
        },
        idempotency_key=corr,
    )
    if not created.get("ok"):
        print(json.dumps({"ok": False, "stage": "create", "detail": created}, default=str))
        return 1
    tid = str(created["task_id"])
    auth = ior.authorize_ops_task(
        "antigravity",
        tid,
        owner_actor=os.getenv("RALFIA_OWNER_ID") or "INNEROS_PHASED_CANARY",
        channel="synthetic_canary",
    )
    if not auth.get("ok"):
        print(json.dumps({"ok": False, "stage": "authorize", "task_id": tid, "detail": auth}, default=str))
        return 1
    claim = ior.claim_ops_task(
        "antigravity",
        task_id=tid,
        owner_approved=True,
        owner_actor="INNEROS_PHASED_CANARY",
    )
    if not claim.get("ok"):
        print(json.dumps({"ok": False, "stage": "claim", "task_id": tid, "detail": claim}, default=str))
        return 1

    worktree = Path(str(claim.get("worktree") or "")).expanduser()
    from inneros_core_runtime import execution_receipts as receipts

    before_sha = str(claim.get("git_baseline_sha") or claim.get("git_before_sha") or "").strip()
    if not before_sha:
        before_sha = receipts.git_head(worktree)
    marker = worktree / "docs" / "PHASED_PARTIAL_CANARY.md"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(f"# phased canary\n\n corr={corr}\n", encoding="utf-8")
    # Deliberately no git commit — partial should salvage uncommitted objective file.

    platform_tests = Path(
        os.getenv(
            "INNEROS_PLATFORM_GIT",
            "/home/rlopez/inneros/inneros_core/var/deploy-clones/innerops-agentic-platform-main/platform",
        )
    )
    test_file = platform_tests / "tests" / "test_ops_phased_delivery.py"
    py = os.getenv("INNEROS_CANARY_PYTHON", sys.executable)
    proc = subprocess.run(
        [py, "-m", "pytest", str(test_file), "-q"],
        cwd=str(platform_tests),
        capture_output=True,
        text=True,
        timeout=120,
    )
    test_results = {
        "exit_code": proc.returncode,
        "ok": proc.returncode == 0,
        "stdout_tail": (proc.stdout or "")[-800:],
        "stderr_tail": (proc.stderr or "")[-800:],
    }

    from inneros_core_runtime import ops_phased_delivery as opd

    fail_evidence = {
        "notes": "phased_delivery_canary: verify ok, no commit, media pending",
        "git_before_sha": before_sha,
        "receipt_error": "no_new_commit_for_task",
        "test_results": test_results,
        "headless_primary": "phased_delivery_canary",
        "synthetic_canary": True,
    }
    task_doc = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    terminal_status, fail_evidence = opd.resolve_terminal_on_executor_failure(
        task_doc,
        fail_evidence,
        requested_status="blocked",
        worktree=worktree,
        before_sha=before_sha,
    )
    complete = ior.complete_ops_task(
        "antigravity",
        tid,
        claim_token=str(claim.get("claim_token") or ""),
        status=terminal_status,
        evidence=fail_evidence,
    )
    task_after = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    report = {
        "ok": str(task_after.get("status") or "") == "partial" and complete.get("ok"),
        "generated_at": _utc(),
        "task_id": tid,
        "correlation_id": corr,
        "complete": complete,
        "terminal_status": task_after.get("status"),
        "owner_outcome_class": task_after.get("owner_outcome_class"),
        "owner_next_action": (task_after.get("owner_next_action") or "")[:300],
        "phased_delivery": (task_after.get("candidate_evidence") or {}).get("phased_delivery")
        or (task_after.get("evidence") or {}).get("phased_delivery"),
        "worktree": str(worktree),
        "uncommitted_marker": str(marker),
    }
    out = ROOT.parent / "var" / "evidence" / f"ops_phased_delivery_canary_{corr}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({**report, "path": str(out)}, indent=2, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())