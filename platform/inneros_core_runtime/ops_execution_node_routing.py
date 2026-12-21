"""Enrutamiento Intel/AMD para OPS: owner elige nodo, default Antigravity→Intel, failover HA."""

from __future__ import annotations

import os
import random
from datetime import datetime, timezone
from typing import Any

from inneros_core_runtime import cursor_headless_lanes as chl
from inneros_core_runtime import interactive_provider_lanes as ipl
from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from raphiia_openai import mongo_store

_NODE_ALIASES_INTEL = frozenset(
    {"intel", "ia", "primary", "ralfiia-intel", "ralphi-ia", "inneros-intel", "1.4", "local-intel-4"}
)
_NODE_ALIASES_AMD = frozenset(
    {"amd", "gpu", "secondary", "ralfiia-amd", "gpu_worker", "1.5", "local-amd-5", "192.168.1.5"}
)
_NODE_AUTO = frozenset({"auto", "balancer", "balance", "ha", "any", "random"})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


_NODE_TEXT_MARKERS_AMD = (
    " en amd",
    " al amd",
    " nodo amd",
    " antigravity amd",
    "antigravity en amd",
    "ralfiia-amd",
    "192.168.1.5",
    " local-amd",
    " gpu worker",
    " en la .5",
    " en 1.5",
)
_NODE_TEXT_MARKERS_INTEL = (
    " en intel",
    " al intel",
    " nodo intel",
    " antigravity intel",
    "antigravity en intel",
    "ralfiia-intel",
    "192.168.1.4",
    " local-intel",
    " en la .4",
    " en 1.4",
)


def infer_execution_node_from_task(task: dict[str, Any]) -> str | None:
    """Detect owner intent in title/objective (ChatGPT/Alexa NL) without MCP args."""
    parts = [
        str(task.get("title") or ""),
        str(task.get("objective") or ""),
        str((task.get("payload") or {}).get("intent") or ""),
    ]
    text = " ".join(parts).lower()
    if not text.strip():
        return None
    if any(m in text for m in _NODE_TEXT_MARKERS_AMD):
        return "amd"
    if any(m in text for m in _NODE_TEXT_MARKERS_INTEL):
        return "intel"
    compact = text.replace(" ", "")
    if "gpu" in compact and "github" not in compact[:20]:
        # "en la gpu" / worker GPU node, not "github"
        if "amd" in text or "1.5" in text or "ralfiia-amd" in text:
            return "amd"
    return None


def normalize_node(value: Any) -> str | None:
    raw = str(value or "").strip().lower()
    if not raw:
        return None
    if raw in _NODE_ALIASES_INTEL or "intel" in raw:
        return "intel"
    if raw in _NODE_ALIASES_AMD or raw == "amd":
        return "amd"
    if raw in _NODE_AUTO:
        return "auto"
    return None


def _routing_keys(task: dict[str, Any]) -> list[tuple[str, Any]]:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    out: list[tuple[str, Any]] = []
    for key in (
        "target_execution_node",
        "owner_execution_node",
        "execution_node",
        "target_node",
        "preferred_execution_host",
        "execution_host",
    ):
        if key in payload:
            out.append((f"payload.{key}", payload.get(key)))
        if key in task:
            out.append((key, task.get(key)))
    return out


def default_node_for_provider(provider: str) -> str:
    prov = (provider or "").strip().lower()
    if prov == "antigravity":
        return normalize_node(os.getenv("INNEROS_ANTIGRAVITY_DEFAULT_EXECUTION_NODE", "intel")) or "intel"
    return normalize_node(os.getenv("INNEROS_DEFAULT_EXECUTION_NODE", "intel")) or "intel"


def pick_balanced_node(provider: str) -> str:
    """Elige nodo con más slots libres; si empate, Antigravity default Intel."""
    prov = (provider or "").strip().lower()
    here = chl.node_role()
    peer = chl.peer_role()
    slots_here = ipl.available_slots(prov) if prov in {"codex", "antigravity"} else chl.available_slots()
    peer_alive = ipl.peer_is_alive(prov) if prov in {"codex", "antigravity"} else chl.peer_is_alive()
    if not peer_alive:
        return here
    if slots_here > 0:
        return here
    return peer if peer else default_node_for_provider(prov)


def apply_execution_node_at_create(
    doc: dict[str, Any],
    execution_node: str | None = None,
    *,
    fail_closed: bool | None = None,
) -> dict[str, Any]:
    """Registra nodo objetivo al crear (ChatGPT/MCP): intel, amd, auto, o default Antigravity→Intel."""
    prov = str(doc.get("assignee") or doc.get("preferred_provider") or "").strip().lower()
    payload = dict(doc.get("payload") or {})
    raw = (
        (execution_node or "").strip()
        or str(
            payload.get("target_execution_node")
            or payload.get("owner_execution_node")
            or payload.get("target_node")
            or payload.get("execution_node")
            or ""
        ).strip()
        or None
    )
    reason = ""
    node = normalize_node(raw) if raw else None
    if not node:
        inferred = infer_execution_node_from_task(doc)
        if inferred:
            node = inferred
            reason = f"create:inferred_text→{node}"
    if node == "auto":
        node = pick_balanced_node(prov)
        reason = f"create:auto→{node}"
    elif not node:
        node = default_node_for_provider(prov)
        reason = f"create:default→{node}"
    elif not reason:
        reason = f"create:explicit→{node}"
    payload["target_node"] = node
    payload["execution_node"] = node
    payload["owner_execution_node"] = node
    payload["preferred_execution_host"] = node
    payload["execution_node_resolved"] = node
    payload["execution_node_resolved_reason"] = reason
    if fail_closed is not False and node in {"intel", "amd"}:
        payload["fail_closed_on_node_mismatch"] = True
        payload["required_claim_execution_role"] = node
    doc["payload"] = payload
    doc["owner_execution_node"] = node
    doc["target_execution_node"] = node
    doc["preferred_execution_host"] = node
    doc["execution_node_resolved_reason"] = reason
    return doc


def resolve_target_node(task: dict[str, Any], provider: str) -> tuple[str, str]:
    for src, raw in _routing_keys(task):
        node = normalize_node(raw)
        if not node:
            continue
        if node == "auto":
            picked = pick_balanced_node(provider)
            return picked, f"{src}:auto→{picked}"
        return node, src
    default = default_node_for_provider(provider)
    return default, f"provider_default:{default}"


def stamp_routing_on_task(task_id: str, *, provider: str | None = None) -> dict[str, Any]:
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": task_id}
    prov = (provider or task.get("assignee") or task.get("preferred_provider") or "").strip().lower()
    target, reason = resolve_target_node(task, prov)
    payload = dict(task.get("payload") or {})
    payload["target_execution_node"] = target
    payload["preferred_execution_host"] = target
    payload["execution_node_resolved"] = target
    payload["execution_node_resolved_reason"] = reason
    payload["owner_execution_node"] = target
    payload["target_node"] = target
    payload["execution_node"] = target
    if target in {"intel", "amd"} and payload.get("fail_closed_on_node_mismatch") is not False:
        payload["required_claim_execution_role"] = target
    patch = {
        "preferred_execution_host": target,
        "target_execution_node": target,
        "owner_execution_node": target,
        "execution_node_resolved_at": _now(),
        "execution_node_resolved_reason": reason,
        "updated_at": _now(),
        "payload": payload,
    }
    db[OPS_TASKS_COL].update_one({"task_id": task_id}, {"$set": patch})
    return {"ok": True, "task_id": task_id, "target_node": target, "reason": reason}


def _fail_closed_node(task: dict[str, Any]) -> bool:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    flag = payload.get("fail_closed_on_node_mismatch")
    if flag is True or str(flag or "").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    req = normalize_node(
        payload.get("required_claim_execution_role")
        or payload.get("required_execution_node")
        or ""
    )
    return req in {"intel", "amd"}


def should_claim_on_this_node(task: dict[str, Any], provider: str) -> tuple[bool, str, str]:
    """(allowed, reason, target_node) — si no, el peer debe reclamar."""
    target, route_reason = resolve_target_node(task, provider)
    prov = (provider or "").strip().lower()
    here = chl.node_role()
    if target != here:
        try:
            from inneros_core_runtime import ops_peer_degradation as opd

            if opd.allow_intel_steering(task):
                target = here
                route_reason = "degraded_intel_steering"
        except Exception:
            pass
    if target != here:
        return False, f"target_node:{target}≠{here}", target
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    owner_pick = normalize_node(payload.get("owner_execution_node") or "")
    if owner_pick and owner_pick != "auto" and owner_pick != here:
        return False, f"explicit_owner_node:{owner_pick}", owner_pick
    if prov in {"codex", "antigravity"}:
        allowed, reason = ipl.should_this_node_run_task(prov, task)
        return allowed, reason, target
    allowed, reason = chl.should_this_node_run_task(task)
    return allowed, reason, target


def describe_routing(task: dict[str, Any], *, event: str = "") -> str:
    from inneros_core_runtime import inneros_execution_node as ien

    target = str(
        task.get("target_execution_node")
        or (task.get("payload") or {}).get("execution_node_resolved")
        or (task.get("payload") or {}).get("preferred_execution_host")
        or ""
    ).strip()
    label, host = ien.node_display(task)
    tlabel = {"intel": "Intel", "amd": "AMD"}.get(target.lower(), target.upper() if target else "")
    if event in ("auth_request", "authorized", "authorized_pending_claim", "authorized_pending_peer"):
        if tlabel:
            return f"Nodo previsto para ejecutar: {tlabel}"
        return f"Nodo previsto: {default_node_for_provider(str(task.get('assignee') or ''))}"
    if tlabel and tlabel != label:
        return f"Ejecutando en {label} ({host}) · Objetivo era {tlabel}"
    if event in ("claimed", "in_progress", "running"):
        prov = str(task.get("assignee") or "?").strip().upper()
        return f"Ejecutando en {label} ({host}) · Agente {prov}"
    return ien.format_taken_by(task)