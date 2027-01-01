"""Cola OPS: reconciliación periódica para que autorización → claim → spawn no se pierda."""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from raphiia_openai import mongo_store

OWNER_AUTH_CHANNELS = frozenset(
    {
        "inneros_push",
        "owner_order",
        "inneros_owner",
        "whatsapp",
        "alexa",
        "pwa",
        "telegram",
        "ha",
    }
)
_STALE_CLAIM_MINUTES = 3


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _provider(task: dict[str, Any]) -> str:
    return str(task.get("assignee") or task.get("preferred_provider") or "").strip().lower()


def _parse_ts(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        try:
            return datetime.fromtimestamp(float(raw), tz=timezone.utc)
        except (ValueError, OSError):
            return None
    s = str(raw).strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def owner_dispatch_eligible(task: dict[str, Any]) -> bool:
    """Tras autorización real del owner, la cola puede ejecutar sin empuje manual."""
    if not task.get("owner_authorized_at"):
        return False
    ch = str(task.get("owner_authorization_channel") or "").lower()
    if ch in OWNER_AUTH_CHANNELS:
        return True
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if str(payload.get("interaction_mode") or "").lower() == "autonomous":
        return True
    if isinstance(payload.get("autonomy_policy"), dict) and payload.get("autonomy_policy"):
        return True
    return False


def project_claimable_status(task_id: str) -> dict[str, Any]:
    """Mongo debe reflejar cola claimable cuando el owner ya aprobó."""
    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task.get("owner_authorized_at"):
        return {"ok": False, "skipped": "not_owner_authorized"}
    prov = _provider(task)
    if not prov:
        return {"ok": False, "skipped": "no_assignee"}
    awaiting = f"awaiting_{prov}_claim"
    status = str(task.get("status") or "").lower()
    patch: dict[str, Any] = {"updated_at": _utc_now()}
    changed = False
    if status in {"awaiting_owner_decision", "proposed", "waiting_for_binding", "waiting_for_model_binding"}:
        patch["status"] = awaiting
        changed = True
    if owner_dispatch_eligible(task):
        if task.get("do_not_auto_dispatch"):
            patch["do_not_auto_dispatch"] = False
            changed = True
        payload = dict(task.get("payload") or {})
        if payload.get("do_not_auto_dispatch"):
            payload["do_not_auto_dispatch"] = False
            patch["payload"] = payload
            changed = True
    if not changed:
        return {"ok": True, "task_id": tid, "skipped": "already_projected"}
    db[OPS_TASKS_COL].update_one({"task_id": tid}, {"$set": patch})
    return {"ok": True, "task_id": tid, "projected": True, "status": patch.get("status", status)}


def should_release_stale_claim(task: dict[str, Any], *, now: datetime | None = None) -> bool:
    """Headless claims with no PID can be stale; IDE claims never are.

    Cursor/Codex interactive work has no headless PID. Treating that as
    stale_claim_no_execution released live IDE leases after the 1h claim
    window even though zombie protection had already held them.
    Expired IDE leases are recovered by ops_interactive_recovery.
    """
    try:
        from inneros_core_runtime.ops_headless_zombie_reconciler import (
            _is_interactive_executor,
        )

        if _is_interactive_executor(task):
            return False
    except Exception:
        pass
    clock = now or datetime.now(timezone.utc)
    cutoff = clock - timedelta(minutes=_STALE_CLAIM_MINUTES)
    claimed_at = _parse_ts(task.get("claimed_at"))
    has_error = bool(str(task.get("claim_error") or "").strip())
    no_exec = not task.get("provider_execution_started_at") and not task.get("headless_execution_pid")
    ghost_started = bool(task.get("provider_execution_started_at")) and not task.get("headless_execution_pid")
    stale_time = claimed_at is not None and claimed_at < cutoff
    if not has_error and not stale_time and not (ghost_started and stale_time):
        return False
    return bool(has_error or (no_exec and stale_time) or (ghost_started and stale_time))


def reconcile_stale_claims(*, limit: int = 20) -> dict[str, Any]:
    """Libera claims que bloquean el único carril Antigravity/Codex sin ejecución real."""
    from inneros_core_runtime import interactive_ops_runner as ior

    db = mongo_store.get_db()
    filt = {
        "status": {"$in": ["claimed", "in_progress", "running"]},
        "assignee": {"$in": ["antigravity", "codex", "cursor", "gemini", "meta"]},
        "owner_authorized_at": {"$exists": True, "$ne": None},
        "execution_stop": {"$ne": True},
        "$or": [
            {"claim_error": {"$exists": True, "$nin": [None, ""]}},
            {"worktree": {"$in": [None, ""]}, "repo": {"$exists": True, "$ne": ""}},
            {
                "provider_execution_started_at": {"$exists": False},
                "headless_execution_pid": {"$exists": False},
            },
        ],
    }
    rows = list(db[OPS_TASKS_COL].find(filt, {"_id": 0}).sort("claimed_at", 1).limit(max(1, min(limit, 50))))
    released: list[dict[str, Any]] = []
    for task in rows:
        tid = str(task.get("task_id") or "")
        if not tid:
            continue
        if not should_release_stale_claim(task):
            continue
        claimed_at = _parse_ts(task.get("claimed_at"))
        has_error = bool(str(task.get("claim_error") or "").strip())
        no_exec = not task.get("provider_execution_started_at") and not task.get("headless_execution_pid")
        ghost_started = bool(task.get("provider_execution_started_at")) and not task.get("headless_execution_pid")
        stale_time = claimed_at is not None and claimed_at < (
            datetime.now(timezone.utc) - timedelta(minutes=_STALE_CLAIM_MINUTES)
        )
        if has_error or (no_exec and stale_time) or (ghost_started and stale_time):
            reason = str(task.get("claim_error") or "stale_claim_no_execution")
            # Strip any prefix a previous reconcile pass already added. Without
            # this the field grew without bound: each cycle read its own output
            # and prepended again, producing "queue_reconcile:queue_reconcile:
            # queue_reconcile:..." thousands of characters long, which buried
            # the real cause and made the loop unreadable.
            while reason.startswith("queue_reconcile:"):
                reason = reason[len("queue_reconcile:"):]
            reason = reason.strip() or "stale_claim_no_execution"
            if ghost_started and not has_error:
                reason = "ghost_execution_started_without_pid"
            ior._release_claim(  # noqa: SLF001 — reconciler compartido con runner
                db,
                tid,
                reason=f"queue_reconcile:{reason[:80]}",
                details={"reconcile": True},
            )
            released.append({"task_id": tid, "reason": reason})
    return {"ok": True, "released": released, "count": len(released)}


def reconcile_owner_authorized_queue(*, limit: int = 30) -> dict[str, Any]:
    """Tareas aprobadas que siguen en estados pre-claim."""
    db = mongo_store.get_db()
    rows = list(
        db[OPS_TASKS_COL]
        .find(
            {
                "owner_authorized_at": {"$exists": True, "$ne": None},
                "status": {"$in": ["awaiting_owner_decision", "proposed", "waiting_for_binding"]},
                "execution_stop": {"$ne": True},
            },
            {"_id": 0, "task_id": 1},
        )
        .sort("owner_authorized_at", 1)
        .limit(max(1, min(limit, 50)))
    )
    projected = []
    for row in rows:
        tid = str(row.get("task_id") or "")
        if not tid:
            continue
        out = project_claimable_status(tid)
        if out.get("projected"):
            projected.append(tid)
    return {"ok": True, "projected": projected, "count": len(projected)}


def reconcile_ops_queue(*, limit: int = 30) -> dict[str, Any]:
    """Entrada única del autopiloto / timer."""
    stale = reconcile_stale_claims(limit=limit)
    auth = reconcile_owner_authorized_queue(limit=limit)
    try:
        from inneros_core_runtime.ops_execution_coherence import notify_stopped_phone_runs

        stopped = notify_stopped_phone_runs(limit=limit)
    except Exception as exc:
        stopped = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
    return {"ok": True, "stale_claims": stale, "owner_authorized": auth, "stopped_phone_runs": stopped}


def resolve_coding_claim_node(task: dict[str, Any], *, default_provider: str = "antigravity") -> str | None:
    """Implementación en worktree (Intel) aunque el deploy runtime sea AMD."""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if not payload.get("worktree_required") and not str(task.get("repo") or "").strip():
        return None
    repo = str(task.get("repo") or payload.get("scope_repo") or "").lower()
    if "inneros-agentic-platform" in repo or payload.get("canonical_repo"):
        deploy = str(payload.get("deploy_target_node") or "").lower()
        if deploy == "amd" and not str(payload.get("execution_owner") or "").lower() == "chatgpt":
            return "intel"
    from inneros_core_runtime import ops_execution_node_routing as oenr

    return oenr.default_node_for_provider(default_provider)


def stamp_coding_claim_routing(task_id: str) -> dict[str, Any]:
    """Evita bloqueo target_node:amd en autopiloto Intel para tareas de código."""
    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    node = resolve_coding_claim_node(task)
    if not node:
        return {"ok": True, "skipped": "no_routing_override"}
    payload = dict(task.get("payload") or {})
    patch = {
        "target_execution_node": node,
        "target_node": node,
        "execution_node": node,
        "updated_at": _utc_now(),
        "payload.target_execution_node": node,
        "payload.target_node": node,
        "payload.execution_node": node,
        "payload.required_claim_execution_role": node,
        "payload.execution_node_resolved": node,
        "payload.execution_node_resolved_reason": "coding_worktree_local_claim",
    }
    if payload.get("deploy_target_node"):
        patch["payload.deploy_target_node"] = payload["deploy_target_node"]
    db[OPS_TASKS_COL].update_one({"task_id": tid}, {"$set": patch})
    return {"ok": True, "task_id": tid, "claim_node": node}