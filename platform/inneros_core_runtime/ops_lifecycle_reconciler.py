"""Automatic recovery for stuck ops lifecycle (process, completion, notifications)."""

from __future__ import annotations

import os
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime import ops_execution_state as oes
from inneros_core_runtime import ops_lifecycle as ol
from raphiia_openai import mongo_store, ralfia_time


def reconcile_ops_lifecycle(*, limit: int = 20) -> dict[str, Any]:
    db = mongo_store.get_db()
    out: dict[str, Any] = {"ok": True, "actions": []}

    # F: stale binding projection
    for task in db[OPS_TASKS_COL].find(
        {"status": {"$in": ["in_progress", "claimed", "verification", "completed"]}},
        {"_id": 0},
    ).sort("updated_at", -1).limit(limit):
        tid = str(task.get("task_id") or "")
        if ol.is_protected_live_canary(tid) and str(task.get("status")) == "in_progress":
            pid = task.get("headless_pid") or (task.get("headless_last_result") or {}).get("pid")
            if pid:
                continue
        eb = (task.get("evidence") or {}).get("execution_binding") or {}
        cur = task.get("current_execution_state") or {}
        if eb and not cur:
            oes.refresh_current_execution_state(task, event="reconcile_projection", actor="lifecycle_reconciler")
            out["actions"].append({"task_id": tid, "action": "refresh_execution_state"})

    # C0: owner auth expired but task still awaits approval → renew + push
    from inneros_core_runtime import ops_owner_decision_registry as oodr

    for row in mongo_store.get_db()["atlas_ops_owner_decisions"].find(
        {"status": "expired"},
        {"_id": 0},
    ).sort("updated_at", -1).limit(limit):
        tid = str(row.get("task_id") or row.get("_id") or "")
        if not tid or ol.is_protected_live_canary(tid):
            continue
        task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
        if not task or not oodr._task_still_needs_owner_auth(task):
            continue
        notes = task.get("lifecycle_notifications") or []
        flag = f"owner_auth_renewed:{tid}:{int(row.get('updated_at') or 0)}"
        if flag in notes:
            continue
        pub = oodr.publish_decision_request(task)
        if not pub.get("ok"):
            out["actions"].append({"task_id": tid, "action": "renew_owner_auth", **pub})
            continue
        try:
            from inneros_core_runtime.notifications.ops_task_alerts import notify_ops_owner_authorization_request

            notify_ops_owner_authorization_request(task, force=True)
        except Exception as exc:
            out["actions"].append({"task_id": tid, "action": "renew_owner_auth", "notify_error": str(exc)[:200]})
            continue
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {"$addToSet": {"lifecycle_notifications": flag}},
        )
        out["actions"].append({"task_id": tid, "action": "renew_owner_auth", "ok": True, "nonce": pub.get("nonce")})

    # C: pending temporal completion replay
    for task in db[OPS_TASKS_COL].find(
        {"pending_temporal_completion": {"$exists": True}},
        {"_id": 0},
    ).limit(limit):
        tid = str(task.get("task_id") or "")
        if ol.is_protected_live_canary(tid):
            continue
        rep = ol.replay_pending_temporal_completion(task)
        out["actions"].append({"task_id": tid, "action": "replay_temporal", **rep})

    # D/E: terminal missing WhatsApp or ChatGPT handoff
    for task in db[OPS_TASKS_COL].find(
        {"status": {"$in": list(ol.TERMINAL)}},
        {"_id": 0},
    ).sort("updated_at", -1).limit(limit):
        tid = str(task.get("task_id") or "")
        notes = task.get("lifecycle_notifications") or []
        if task.get("status") == "completed" and f"owner_terminal_whatsapp:{tid}:completed" not in notes:
            ol.emit_owner_terminal_whatsapp(task, previous_status="verification")
            out["actions"].append({"task_id": tid, "action": "emit_terminal_whatsapp"})
        if task.get("status") in {"verification", "completed"}:
            key = f"TASK_COMPLETION_READY_FOR_REVIEW:{tid}:verification"
            exists = db["ralfia_agent_messages"].find_one({"idempotency_key": key}, {"_id": 1})
            if not exists and not ol.is_protected_live_canary(tid):
                ol.emit_chatgpt_completion_handoff(task, phase=str(task.get("status")))
                out["actions"].append({"task_id": tid, "action": "emit_chatgpt_handoff"})

    # B: verification with runner failure evidence → blocked (historical bug: always wrote verification)
    for task in db[OPS_TASKS_COL].find(
        {"status": "verification"},
        {"_id": 0},
    ).sort("updated_at", -1).limit(limit):
        tid = str(task.get("task_id") or "")
        if ol.is_protected_live_canary(tid):
            continue
        cand = task.get("candidate_evidence") if isinstance(task.get("candidate_evidence"), dict) else {}
        agent = task.get("candidate_agent_result") if isinstance(task.get("candidate_agent_result"), dict) else {}
        if not ol._candidate_evidence_indicates_failure(cand, agent):
            continue
        prev = str(task.get("status") or "verification")
        now = ralfia_time.now_utc_iso()
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "status": "verification"},
            {
                "$set": {
                    "status": "blocked",
                    "blocked_at": now,
                    "updated_at": now,
                    "lifecycle_repair": "verification_failure_coerced_blocked",
                },
                "$inc": {"revision": 1},
            },
        )
        task2 = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or task
        ol.emit_owner_terminal_whatsapp({**task2, "status": "blocked"}, previous_status=prev)
        ol.emit_chatgpt_completion_handoff({**task2, "status": "blocked"}, phase="blocked")
        out["actions"].append({"task_id": tid, "action": "coerce_verification_to_blocked"})

    # A: headless finished but still in_progress
    for task in db[OPS_TASKS_COL].find(
        {"status": "in_progress", "headless_execution_finished_at": {"$exists": True}},
        {"_id": 0},
    ).sort("updated_at", -1).limit(limit):
        tid = str(task.get("task_id") or "")
        if ol.is_protected_live_canary(tid):
            continue
        hl = task.get("headless_last_result") or {}
        if hl.get("completion_submitted") is False and task.get("pending_temporal_completion"):
            ol.replay_pending_temporal_completion(task)
            out["actions"].append({"task_id": tid, "action": "recover_stuck_in_progress"})

    from inneros_core_runtime import ops_headless_zombie_reconciler as ohz
    from inneros_core_runtime import ops_temporal_executor_reconcile as oter

    temporal_exec = oter.reconcile_temporal_executor_projection(limit=limit, dry_run=False)
    if temporal_exec.get("actions"):
        out["actions"].extend(
            {"task_id": a.get("task_id"), "action": "temporal_executor_reconcile", **a}
            for a in temporal_exec.get("actions") or []
        )

    zombie = ohz.reconcile_headless_zombies(limit=limit, dry_run=False)
    if zombie.get("actions"):
        out["actions"].extend(
            {"task_id": a.get("action", {}).get("task_id"), "action": "repair_headless_zombie", **a}
            for a in zombie.get("actions") or []
        )

    out["at"] = ralfia_time.now_utc_iso()
    return out
