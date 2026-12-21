"""Cuándo la autorización owner debe ser PWA/ntfy real, no autopilot_trust."""

from __future__ import annotations

from typing import Any

_EXTERNAL_IDE_PROVIDERS = frozenset({"cursor", "codex", "antigravity", "gemini", "chatgpt"})


def requires_owner_pwa_authorization(task: dict[str, Any]) -> bool:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("owner_pwa_required") is True:
        return True
    if payload.get("autopilot_owner_trust_forbidden") is True:
        return True
    summary = task.get("owner_execution_summary")
    if isinstance(summary, dict):
        if summary.get("requires_owner_authorization"):
            return True
        if summary.get("requires_external_credit_authorization"):
            return True
    preview = task.get("execution_binding_preview")
    if isinstance(preview, dict) and preview.get("allowed") is False:
        return True
    assignee = str(task.get("assignee") or task.get("preferred_provider") or "").strip().lower()
    if assignee in _EXTERNAL_IDE_PROVIDERS:
        return True
    corr = str(task.get("correlation_id") or "").strip().upper()
    if corr.startswith("MEDIA-") or corr.startswith("VIDEO-"):
        return True
    from_agent = str(task.get("from_agent") or "").strip().lower()
    if from_agent and from_agent not in {"inneros_fleet_canary_matrix", "inneros_node_e2e"}:
        if any(x in from_agent for x in ("cursor", "owner", "chatgpt", "dot", "pwa", "ralfia")):
            return True
    return False


def blocks_autopilot_trust(task: dict[str, Any]) -> bool:
    return requires_owner_pwa_authorization(task)