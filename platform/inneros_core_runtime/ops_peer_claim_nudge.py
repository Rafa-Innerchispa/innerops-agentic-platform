"""Tras autorización owner en Intel, encolar claim en el nodo peer (AMD/Intel)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from raphiia_openai import mongo_store

from inneros_core_runtime.coordination_live import OPS_TASKS_COL


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def record_peer_claim_request(
    task_id: str,
    *,
    target_node: str,
    reason: str = "owner_authorized_deferred",
) -> dict[str, Any]:
    """Persist nudge so peer autopilot tiene trabajo explícito (no depende de PWA en el nodo correcto)."""
    tid = (task_id or "").strip()
    node = (target_node or "").strip().lower()
    if not tid or node not in {"intel", "amd"}:
        return {"ok": False, "error": "task_id_and_target_required"}
    key = f"ops_peer_claim_nudge_{node}"
    db = mongo_store.get_db()
    db[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {
                "peer_claim_requested_at": _now(),
                "peer_claim_target_node": node,
                "peer_claim_request_reason": reason[:200],
                "updated_at": _now(),
            }
        },
    )
    row = mongo_store.get_coordination_state(key)
    state = (row.get("state") or {}) if row.get("ok") else {}
    queue = list(state.get("queue") or [])
    queue = [q for q in queue if str(q.get("task_id") or "") != tid]
    queue.append({"task_id": tid, "requested_at": _now(), "reason": reason[:120]})
    queue = queue[-50:]
    mongo_store.upsert_coordination_state(key=key, data={"queue": queue})
    return {"ok": True, "task_id": tid, "target_node": node, "queue_len": len(queue)}


def drain_nudges_for_this_node(*, node_role: str) -> list[str]:
    """Devuelve task_ids pendientes para este nodo (autopilot los prioriza)."""
    node = (node_role or "").strip().lower()
    if node not in {"intel", "amd"}:
        return []
    key = f"ops_peer_claim_nudge_{node}"
    row = mongo_store.get_coordination_state(key)
    state = (row.get("state") or {}) if row.get("ok") else {}
    out: list[str] = []
    for item in state.get("queue") or []:
        tid = str(item.get("task_id") or "").strip()
        if tid:
            out.append(tid)
    return out


def acknowledge_peer_claim(task_id: str, *, target_node: str) -> None:
    tid = (task_id or "").strip()
    node = (target_node or "").strip().lower()
    if not tid or node not in {"intel", "amd"}:
        return
    key = f"ops_peer_claim_nudge_{node}"
    row = mongo_store.get_coordination_state(key)
    state = (row.get("state") or {}) if row.get("ok") else {}
    queue = [q for q in (state.get("queue") or []) if str(q.get("task_id") or "") != tid]
    mongo_store.upsert_coordination_state(key=key, data={"queue": queue})
    mongo_store.get_db()[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {"$unset": {"peer_claim_requested_at": "", "peer_claim_target_node": "", "peer_claim_request_reason": ""}},
    )