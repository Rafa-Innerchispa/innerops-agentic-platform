"""Same-order Temporal retry: replay pending completion; never duplicate a live workflow."""

from __future__ import annotations

from typing import Any

from inneros_core_runtime.ops_headless_zombie_reconciler import _is_zombie, repair_headless_zombie
from inneros_core_runtime.ops_lifecycle import replay_pending_temporal_completion
from inneros_core_runtime.ops_temporal_recovery import reopen_ops_temporal_execution


def same_order_keys(task: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    for field in ("correlation_id", "source_message_id", "idempotency_key", "human_task_id"):
        val = str(task.get(field) or "").strip()
        if val and val not in keys:
            keys.append(val)
    return keys


def reconcile_same_order(task: dict[str, Any], *, dry_run: bool = False) -> dict[str, Any]:
    """If verification / pending Temporal complete exists, replay. Do not start a second workflow."""
    tid = str(task.get("task_id") or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    status = str(task.get("status") or "").lower()
    if status in {"verification", "changes_required", "review_changes_required"}:
        if dry_run:
            return {"ok": True, "task_id": tid, "action": "would_replay_or_wait_review", "status": status}
        if isinstance(task.get("pending_temporal_completion"), dict):
            return replay_pending_temporal_completion(task)
        return {"ok": True, "task_id": tid, "action": "noop_review_or_verification", "zombie": False}

    is_z, reason = _is_zombie(task)
    if not is_z:
        return {"ok": True, "task_id": tid, "action": "noop", "reason": "not_zombie", "order_keys": same_order_keys(task)}
    if dry_run:
        return {"ok": True, "task_id": tid, "action": "would_repair", "zombie_reason": reason}
    repaired = repair_headless_zombie(task, dry_run=False)
    if repaired.get("ok"):
        return repaired
    # Last resort: reopen same task_id generation, never a new order.
    return reopen_ops_temporal_execution(tid, reason=f"same_order_retry:{reason}")
