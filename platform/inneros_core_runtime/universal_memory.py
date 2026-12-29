"""InnerOS Universal Memory — lectura consolidada sin nueva base de datos.

La verdad canónica sigue siendo: Mongo (proyección), Temporal (ciclo de vida),
Git/worktrees, checkpoints y dossiers. Este módulo agrega una vista estable para
MCP Small (resumen en get_coordination_live) y detalle vía Capability Gateway.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

from raphiia_openai import mongo_store

VERSION = "inneros.universal_memory.v1"
CAPABILITY_ID = "inneros.universal_memory.snapshot.v1"
OPS_COL = "ralfia_ops_tasks"
CHECKPOINT_COL = "inneros_agent_context_checkpoints"

ACTIVE_STATUSES = frozenset(
    {"running", "in_progress", "claimed", "dispatched", "worker_starting", "verification"}
)
PENDING_STATUSES = frozenset(
    {
        "blocked",
        "waiting",
        "queued",
        "pending_human_review",
        "awaiting_cursor_claim",
        "awaiting_codex_claim",
        "awaiting_antigravity_claim",
        "awaiting_meta_claim",
    }
)
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "superseded", "done"})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _lane_of(task: dict[str, Any]) -> str:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    for key in ("execution_lane", "lane_label"):
        val = payload.get(key) or task.get(key)
        if val:
            return str(val)
    return ""


def _tenant_of(task: dict[str, Any]) -> str:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    for key in ("tenant_id", "tenant", "site_id"):
        val = payload.get(key) or task.get(key)
        if val:
            return str(val)
    return ""


def _project_of(task: dict[str, Any]) -> str:
    return str(
        task.get("project_id")
        or task.get("related_project")
        or task.get("repo")
        or ""
    )[:200]


def _ops_projection(task: dict[str, Any]) -> dict[str, Any]:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    cert = task.get("completion_certification") if isinstance(task.get("completion_certification"), dict) else {}
    binding = task.get("execution_binding") if isinstance(task.get("execution_binding"), dict) else {}
    return {
        "task_id": task.get("task_id"),
        "title": (task.get("title") or "")[:160],
        "status": task.get("status"),
        "assignee": task.get("assignee"),
        "priority": task.get("priority"),
        "lane": _lane_of(task),
        "tenant_id": _tenant_of(task) or None,
        "project": _project_of(task) or None,
        "correlation_id": task.get("correlation_id"),
        "preferred_provider": task.get("preferred_provider") or binding.get("provider_normalized"),
        "preferred_model": task.get("preferred_model"),
        "execution_node": task.get("execution_node") or task.get("target_execution_node"),
        "claim_token": task.get("claim_token"),
        "lease_until": task.get("lease_until"),
        "last_heartbeat_at": task.get("last_heartbeat_at"),
        "worktree": task.get("worktree") or task.get("local_worktree"),
        "work_branch": task.get("work_branch"),
        "execution_truth": {
            "status": task.get("status"),
            "workflow_id": task.get("workflow_id"),
            "run_id": task.get("run_id"),
        },
        "certification_truth": {
            "completion_certification": cert.get("status") or cert.get("verdict"),
            "verification_status": task.get("verification_status"),
        },
        "deploy_truth": {
            "remote_commit_sha": task.get("remote_commit_sha") or payload.get("deploy_sha"),
            "runtime_git_sha": payload.get("runtime_git_sha"),
        },
        "studio_link": payload.get("parent_ops_id") or payload.get("dev_session_id"),
        "checklist_pending": bool(task.get("checklist")) and task.get("status") not in TERMINAL_STATUSES,
        "updated_at": task.get("updated_at"),
    }


def _capacity_slice() -> dict[str, Any]:
    out: dict[str, Any] = {"ok": False}
    try:
        from inneros_core_runtime import local_model_router as lmr

        out["gpu_capacity"] = lmr.gpu_capacity_state()
        out["ok"] = True
    except Exception as exc:
        out["error"] = str(exc)[:200]
    relief_path = os.getenv("INNEROS_RELIEF_STATE", "/home/rlopez/data/ralfia/relief-state.json")
    if os.path.isfile(relief_path):
        try:
            with open(relief_path, encoding="utf-8") as fh:
                out["relief_state"] = json.load(fh)
        except Exception:
            pass
    return out


def build_live_summary(
    *,
    projections: dict[str, Any] | None,
    cluster_degradation: dict[str, Any] | None,
    revision: int = 0,
) -> dict[str, Any]:
    """Resumen ligero para get_coordination_live (sin consultas extra)."""
    proj = projections or {}
    active = list(proj.get("active_tasks") or [])
    blocked = list(proj.get("waiting_or_blocked") or [])
    stale = list(proj.get("stale_workers") or [])
    dup = list(proj.get("duplicate_execution_anomalies") or [])
    return {
        "version": VERSION,
        "detail_capability": CAPABILITY_ID,
        "revision": revision,
        "certified": False,
        "certification_note": (
            "No certificado solo por existir snapshot; requiere "
            "inneros_universal_memory_handoff_probe.py en staging."
        ),
        "truth_model": {
            "canonical_unit": "ops_*",
            "studio": "siempre enlazado a ops_* (dev_swarm crea ops; dev_* es correlación)",
            "inbox": "notificación",
            "llm_required": False,
        },
        "counts": {
            "active": len(active),
            "pending_or_blocked": len(blocked),
            "stale_workers": len(stale),
            "duplicate_anomalies": len(dup),
        },
        "review_triggers": {
            "always": ["get_coordination_live", CAPABILITY_ID],
            "reassign_executor": ["lease_expired", "owner_approved", "fencing_invalidates_prior_claim"],
        },
        "cluster_degradation": cluster_degradation or {},
    }


def snapshot(
    *,
    task_id: str = "",
    include_capacity: bool = True,
    ops_limit: int = 60,
) -> dict[str, Any]:
    """Vista universal legible por humanos y agentes (read-only)."""
    db = mongo_store.get_db()
    filt: dict[str, Any] = {}
    tid = (task_id or "").strip()
    if tid:
        filt["task_id"] = tid

    rows = list(
        db[OPS_COL].find(filt, {"_id": 0}).sort("updated_at", -1).limit(max(1, min(ops_limit, 200)))
    )
    if tid and not rows:
        return {"ok": False, "error": "task_not_found", "task_id": tid, "version": VERSION}

    active: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    terminal: list[dict[str, Any]] = []
    for raw in rows:
        proj = _ops_projection(raw)
        st = (raw.get("status") or "").lower()
        if st in ACTIVE_STATUSES:
            active.append(proj)
        elif st in PENDING_STATUSES or st.startswith("awaiting_"):
            pending.append(proj)
        elif st in TERMINAL_STATUSES:
            terminal.append(proj)
        else:
            pending.append(proj)

    checkpoints: list[dict[str, Any]] = []
    if tid:
        checkpoints = list(
            db[CHECKPOINT_COL]
            .find({"task_id": tid}, {"_id": 0})
            .sort("created_at", -1)
            .limit(8)
        )

    conflicts: list[dict[str, Any]] = []
    seen_claim: dict[str, list[str]] = {}
    for raw in rows:
        ct = raw.get("claim_token")
        if ct:
            seen_claim.setdefault(str(ct), []).append(str(raw.get("task_id")))
    for token, tasks in seen_claim.items():
        if len(tasks) > 1:
            conflicts.append({"type": "shared_claim_token", "claim_token": token, "task_ids": tasks})

    body: dict[str, Any] = {
        "ok": True,
        "version": VERSION,
        "at": _now(),
        "certified": False,
        "operations": {
            "active": active,
            "pending_or_blocked": pending,
            "recent_terminal": terminal[:15],
        },
        "focus_task": _ops_projection(rows[0]) if tid and rows else None,
        "checkpoints": checkpoints,
        "conflicts": conflicts,
        "sources": ["mongo:ralfia_ops_tasks", "mongo:inneros_agent_context_checkpoints", "temporal:workflow"],
    }
    if include_capacity:
        body["capacity"] = _capacity_slice()
    return body