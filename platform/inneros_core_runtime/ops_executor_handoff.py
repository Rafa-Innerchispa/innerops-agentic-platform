"""Handoff productivo entre ejecutores IDE (misma ops_, token anterior invalidado)."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from raphiia_openai import mongo_store

from inneros_core_runtime.agent_provider_registry import normalize_provider
from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime.ops_awaiting_claim import awaiting_claim_status_for_provider


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def handoff_ops_task(
    from_provider: str,
    to_provider: str,
    *,
    task_id: str,
    claim_token: str,
    reason: str = "executor_handoff",
    owner_actor: str = "RAFAEL",
    owner_channel: str = "owner_shell",
) -> dict[str, Any]:
    """Libera lease actual y deja la ops lista para claim del siguiente agente (fencing por token)."""
    from_prov = normalize_provider(from_provider)
    to_prov = normalize_provider(to_provider)
    tid = (task_id or "").strip()
    tok = (claim_token or "").strip()
    if not tid or not tok:
        return {"ok": False, "error": "task_id_and_claim_token_required"}

    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one(
        {"task_id": tid, "claim_token": tok, "assignee": from_prov},
        {"_id": 0},
    )
    if not task:
        return {
            "ok": False,
            "error": "claim_token_mismatch_or_not_assignee",
            "task_id": tid,
            "from_provider": from_prov,
        }

    now = _now()
    from inneros_core_runtime.ops_execution_coherence import aligned_executor_fields

    aligned = aligned_executor_fields(task, to_provider=to_prov, do_not_auto_dispatch=True)
    audit_entry = {
        "at": now,
        "from": from_prov,
        "to": to_prov,
        "reason": reason[:200],
        "invalidated_claim_token": tok[:8] + "…",
        "execution_lane": aligned.get("execution_lane"),
        "preferred_model": aligned.get("preferred_model"),
    }
    next_status = awaiting_claim_status_for_provider(to_prov)
    db[OPS_TASKS_COL].update_one(
        {"task_id": tid, "claim_token": tok},
        {
            "$set": {
                "assignee": to_prov,
                "assigned_to": to_prov,
                "preferred_provider": to_prov,
                "execution_lane": aligned.get("execution_lane"),
                "runner": aligned.get("runner"),
                "preferred_model": aligned.get("preferred_model"),
                "effective_model": aligned.get("effective_model"),
                "do_not_auto_dispatch": True,
                "status": next_status,
                "updated_at": now,
                "owner_authorized_at": now,
                "owner_authorized_by": owner_actor,
                "owner_authorization_channel": owner_channel,
                "last_handoff_at": now,
                "last_handoff_reason": reason[:200],
                "payload": aligned.get("payload") or task.get("payload"),
            },
            "$unset": {
                "claim_token": "",
                "lease_until": "",
                "claimed_at": "",
                "claimed_by": "",
                "claim_host": "",
                "claim_error": "",
                "claim_backoff_until": "",
                "consecutive_claim_failures": "",
            },
            "$inc": {"handoff_generation": 1},
            "$push": {
                "handoff_audit": {
                    "$each": [audit_entry],
                    "$slice": -30,
                },
                "invalidated_claim_tokens": {
                    "$each": [tok],
                    "$slice": -20,
                },
            },
        },
    )
    updated = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    lifecycle_out: dict[str, Any] = {}
    try:
        from inneros_core_runtime.notifications.inneros_owner_lifecycle import notify_lifecycle

        lifecycle_out = notify_lifecycle(
            updated,
            event="authorized_pending_claim",
            detail=f"Handoff {from_prov} → {to_prov}",
            force=False,
        )
    except Exception as exc:
        lifecycle_out = {"ok": False, "error": type(exc).__name__}

    return {
        "ok": True,
        "task_id": tid,
        "from_provider": from_prov,
        "to_provider": to_prov,
        "status": updated.get("status"),
        "handoff_generation": updated.get("handoff_generation"),
        "fencing": {"invalidated_token_prefix": tok[:8]},
        "lifecycle": lifecycle_out,
        "resume_hint": f"{to_prov}_claim_ops_task(task_id={tid!r}, owner_approved=True)",
    }
