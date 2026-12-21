"""Re-open OPS that failed only because headless provider binding was not wired."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from raphiia_openai import mongo_store

_BINDING_MARKERS = ("blocked_execution_not_wired",)


def _binding_evidence_blob(task: dict[str, Any]) -> str:
    ev = task.get("evidence") if isinstance(task.get("evidence"), dict) else {}
    agent = ev.get("agent_result") if isinstance(ev.get("agent_result"), dict) else {}
    parts = [
        str(ev.get("blocked_reason") or ""),
        str(ev.get("notes") or ""),
        str(ev.get("blocker") or ""),
        str(agent.get("blocked_reason") or ""),
        str(agent.get("notes") or ""),
        str(agent.get("response") or ""),
    ]
    journal = task.get("model_execution_journal") if isinstance(task.get("model_execution_journal"), list) else []
    for row in journal[-3:]:
        if isinstance(row, dict):
            parts.append(str(row.get("blocked_reason") or ""))
    return " ".join(parts).lower()


def _binding_only_failure(task: dict[str, Any]) -> bool:
    status = str(task.get("status") or "").lower()
    if status not in {"failed", "blocked"}:
        return False
    if not task.get("owner_authorized_at") or not task.get("claim_token"):
        return False
    blob = _binding_evidence_blob(task)
    return any(m in blob for m in _BINDING_MARKERS)


def reopen_and_respawn_headless(task_id: str) -> dict[str, Any]:
    """After platform fix: reclaim same lease and spawn headless executor again."""
    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "task_not_found"}
    if not _binding_only_failure(task):
        return {"ok": False, "skipped": "not_binding_only_failure", "status": task.get("status")}
    prov = str(task.get("assignee") or task.get("preferred_provider") or "").lower()
    if prov not in {"codex", "antigravity", "cursor", "gemini"}:
        return {"ok": False, "skipped": "unsupported_provider", "provider": prov}
    now = datetime.now(timezone.utc).isoformat()
    from inneros_core_runtime import ops_owner_approval_ha as oah
    from inneros_core_runtime import interactive_provider_bounded_executor as ipbe

    if prov in {"codex", "antigravity"} and not ipbe.owner_authorized_paid_model_exec(task, prov):
        grant = oah.paid_execution_allowed(tid, provider=prov)
        return {"ok": False, "skipped": "paid_exec_still_blocked", "grant": grant}
    db[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {"status": "claimed", "updated_at": now, "lifecycle_repair": "headless_binding_retry"},
            "$unset": {
                "completed_at": "",
                "headless_execution_pid": "",
                "headless_execution_finished_at": "",
                "headless_spawn_last": "",
            },
        },
    )
    spawn: dict[str, Any]
    if prov == "codex":
        from inneros_core_runtime import codex_headless_dispatch as cdx

        spawn = cdx.spawn_headless_execute(tid, force_retry=True)
    elif prov == "antigravity":
        from inneros_core_runtime import antigravity_headless_dispatch as agd

        spawn = agd.spawn_headless_execute(tid, force_retry=True)
    elif prov == "cursor":
        from inneros_core_runtime import cursor_headless_dispatch as chd

        spawn = chd.spawn_headless_execute(tid, force_retry=True)
    else:
        from inneros_core_runtime import gemini_headless_dispatch as ghd

        spawn = ghd.spawn_headless_execute(tid, force_retry=True)
    return {"ok": bool(spawn.get("ok")), "task_id": tid, "provider": prov, "spawn": spawn}