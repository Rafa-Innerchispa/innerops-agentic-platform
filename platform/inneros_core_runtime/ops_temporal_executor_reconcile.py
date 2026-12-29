"""Reconcile Temporal workflow signals with Mongo executor phase and headless receipts."""

from __future__ import annotations

import os
from typing import Any, Callable

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime import ops_lifecycle as ol
from inneros_core_runtime import ops_task_recovery as otr
from raphiia_openai import mongo_store, ralfia_time

_STALL_SEC = int(os.getenv("OPS_TEMPORAL_EXECUTOR_RECONCILE_STALL_SEC", "180"))


def _headless_finished_without_temporal_handoff(task: dict[str, Any]) -> bool:
    if not task.get("headless_execution_finished_at"):
        return False
    hl = task.get("headless_last_result") if isinstance(task.get("headless_last_result"), dict) else {}
    if hl.get("completion_submitted"):
        return False
    if isinstance(task.get("pending_temporal_completion"), dict):
        return False
    status = str(task.get("status") or "").lower()
    if status in ol.TERMINAL or status == "verification":
        return False
    return status in {"in_progress", "claimed", "running"}


def reconcile_temporal_executor_projection(
    *,
    limit: int = 25,
    dry_run: bool = False,
    now_iso: str = "",
    signal_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Detect executor/temporal drift and replay pending completion with revision fencing."""
    db = mongo_store.get_db()
    now = now_iso or ralfia_time.now_utc_iso()
    actions: list[dict[str, Any]] = []

    for task in db[OPS_TASKS_COL].find(
        {
            "status": {"$in": ["in_progress", "claimed", "running", "verification"]},
            "$or": [
                {"pending_temporal_completion": {"$exists": True}},
                {"headless_execution_finished_at": {"$exists": True}},
            ],
        },
        {"_id": 0},
    ).sort("updated_at", -1).limit(limit):
        tid = str(task.get("task_id") or "")
        if not tid or ol.is_protected_live_canary(tid):
            continue

        pending = task.get("pending_temporal_completion")
        if isinstance(pending, dict):
            if dry_run:
                actions.append({"task_id": tid, "action": "would_replay_pending_temporal", "pending": pending})
                continue
            rep = ol.replay_pending_temporal_completion(task)
            actions.append({"task_id": tid, "action": "replay_pending_temporal", **rep})
            continue

        if not _headless_finished_without_temporal_handoff(task):
            continue

        wf_id = str(task.get("workflow_id") or f"ops_task:{tid}")
        temporal = otr._inspect_temporal_workflow(wf_id)  # noqa: SLF001
        if temporal.get("is_running"):
            actions.append(
                {
                    "task_id": tid,
                    "action": "headless_finished_temporal_still_running",
                    "temporal_status": temporal.get("status_name"),
                    "note": "await_completion_signal_not_zombie_promotion",
                }
            )
            continue

        if dry_run:
            actions.append({"task_id": tid, "action": "would_flag_orphan_run", "temporal": temporal})
            continue

        db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "revision": task.get("revision")},
            {
                "$set": {
                    "lifecycle_repair": "temporal_executor_orphan_detected",
                    "temporal_orphan_detected_at": now,
                    "updated_at": now,
                    "updated_by": "ops_temporal_executor_reconcile",
                },
                "$inc": {"revision": 1},
            },
        )
        actions.append(
            {
                "task_id": tid,
                "action": "flagged_orphan_run",
                "temporal_status": temporal.get("status_name"),
            }
        )

    return {"ok": True, "dry_run": dry_run, "actions": actions, "at": now, "stall_seconds": _STALL_SEC}