"""Deterministic tool-profile router for the RalfIA MCP catalog.

The router does not execute tools. It returns the smallest permitted profile
for a task after applying catalog, scope and risk policies.
"""

from __future__ import annotations

import re
from typing import Any

from raphiia_openai import mcp_profiles
from raphiia_openai.mcp_catalog import tool_catalog

_RISK_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}

_PROFILE_SIGNALS: dict[str, tuple[str, ...]] = {
    "quoteops": ("quoteops", "misión de cotización", "mision de cotizacion", "build week"),
    "coordination": (
        "agente",
        "coordinación",
        "coordinacion",
        "tarea",
        "buzón",
        "buzon",
        "handoff",
        "lock",
        "gitlab",
        "merge request",
        "contributorops",
        "mr !",
        "pipeline",
        "rubocop",
        "job trace",
    ),
    "product_catalog": ("producto", "catálogo", "catalogo", "proveedor", "modelo", "ficha técnica", "pdf", "inventario"),
    "quoter": ("cotiz", "quote", "propuesta", "presupuesto", "pdf", "precio"),
    "vero": ("vero", "dile a vero", "facturador", "facturadora", "informe técnico", "informe tecnico"),
    "raul": ("raul", "raúl", "dile a raul", "dile a raúl", "catálogo local", "catalogo local", "hidrata catálogo"),
    "accounting": ("contable", "cuenta por", "pago", "cobro", "cheque", "factura", "accounting"),
    "communications": ("whatsapp", "correo", "email", "mensaje", "grupo", "contacto"),
    "funding": ("fondo", "funding", "grant", "crédito", "credito", "hackathon"),
    "contifico_analytics": ("contifico", "banco", "saldo", "ledger", "transacción", "transaccion"),
    "msp_core": ("cliente", "sitio", "activo", "visita", "técnico", "tecnico", "puerta", "equipo"),
}


def _select_profile(text: str) -> tuple[str, dict[str, int]]:
    normalized = re.sub(r"\s+", " ", (text or "").lower())
    scores = {
        profile: sum(1 for signal in signals if signal in normalized)
        for profile, signals in _PROFILE_SIGNALS.items()
    }
    best_score = max(scores.values(), default=0)
    if best_score == 0:
        return "msp_core", scores
    for profile in _PROFILE_SIGNALS:
        if scores[profile] == best_score:
            return profile, scores
    return "msp_core", scores


def route_tools(
    *,
    title: str,
    body: str = "",
    requested_profile: str | None = None,
    granted_scopes: list[str] | None = None,
    max_risk: str = "medium",
    tenant_id: str | None = None,
    for_model: str | None = None,
    max_tools: int | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    _ = kwargs  # absorb forward-compatible MCP layer fields without breaking older callers
    validation = mcp_profiles.validate_profiles()
    if not validation["ok"]:
        return {"ok": False, "error": "invalid_profile_registry", "validation": validation}

    if max_risk not in _RISK_RANK:
        return {"ok": False, "error": "invalid_max_risk", "available": sorted(_RISK_RANK)}

    scores: dict[str, int] = {}
    if requested_profile:
        profile_name = requested_profile.strip().lower()
        if profile_name not in mcp_profiles.PROFILES:
            return {
                "ok": False,
                "error": "unknown_profile",
                "available": sorted(mcp_profiles.PROFILES),
            }
        selection_reason = "explicit_profile"
    else:
        profile_name, scores = _select_profile(f"{title} {body}")
        selection_reason = "intent_signals"

    profile = mcp_profiles.get_profile(profile_name)
    if not profile.get("ok"):
        return profile

    profile_max_tools = int(profile["max_tools"])
    if max_tools is not None:
        try:
            requested_max = int(max_tools)
        except (TypeError, ValueError):
            return {"ok": False, "error": "invalid_max_tools"}
        if requested_max < 1:
            return {"ok": False, "error": "invalid_max_tools"}
        effective_max_tools = min(requested_max, profile_max_tools)
    else:
        effective_max_tools = profile_max_tools

    granted = set(granted_scopes or [])
    admin = "ralfia:admin" in granted
    risk_ceiling = _RISK_RANK[max_risk]
    selected: list[str] = []
    excluded: list[dict[str, Any]] = []

    for tool_name in profile["tools"]:
        meta = tool_catalog.TOOL_DEFINITIONS.get(tool_name) or {}
        required = set(meta.get("required_scopes") or ["ralfia:read"])
        risk = str(meta.get("risk_level") or "low")
        if granted_scopes is not None and not admin and not required.issubset(granted):
            excluded.append({"tool": tool_name, "reason": "missing_scope", "required_scopes": sorted(required)})
            continue
        if _RISK_RANK.get(risk, _RISK_RANK["high"]) > risk_ceiling:
            excluded.append({"tool": tool_name, "reason": "risk_exceeds_ceiling", "risk": risk})
            continue
        selected.append(tool_name)

    if len(selected) > effective_max_tools:
        overflow = selected[effective_max_tools:]
        selected = selected[:effective_max_tools]
        for tool_name in overflow:
            excluded.append({"tool": tool_name, "reason": "max_tools_cap"})

    recommended_capabilities: list[dict[str, str]] = []
    hay = f"{title} {body}".lower()
    if profile_name == "communications" or any(
        token in hay for token in ("correo", "email", "smtp", "ruijie")
    ):
        recommended_capabilities.extend(
            [
                {
                    "capability_id": "email.send.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Outbound email from allowlisted from_identity (e.g. rlopez@pcdoctor.com.ec).",
                },
                {
                    "capability_id": "email.identities.list.v1",
                    "invoke_via": "capability_invoke",
                    "note": "List send identities without secrets.",
                },
                {
                    "capability_id": "email.sent.query.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Query sent email delivery and IMAP audit ledger without secrets.",
                },
            ]
        )
    if any(
        token in hay
        for token in (
            "gitlab",
            "merge request",
            "contributorops",
            "mr !",
            "!257991",
            "pipeline",
            "job trace",
            "rubocop",
        )
    ):
        recommended_capabilities.extend(
            [
                {
                    "capability_id": "local_gitlab.get_merge_request.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Read MR state for gitlab-org/gitlab (allowlisted paths).",
                },
                {
                    "capability_id": "local_gitlab.list_merge_request_discussions.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Human/bot review threads on the MR.",
                },
                {
                    "capability_id": "local_gitlab.list_merge_request_pipelines.v1",
                    "invoke_via": "capability_invoke",
                    "note": "CI pipelines linked to the MR.",
                },
                {
                    "capability_id": "local_gitlab.list_pipeline_jobs.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Jobs within a pipeline (lint/static-analysis).",
                },
                {
                    "capability_id": "local_gitlab.get_job_trace.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Bounded redacted job log tail.",
                },
            ]
        )
    if profile_name in {"funding", "coordination"} or any(
        token in hay for token in ("opportunity", "submission", "grant", "funding", "dev_swarm", "ops_task")
    ):
        recommended_capabilities.extend(
            [
                {
                    "capability_id": "coordination.messaging.list.v1",
                    "invoke_via": "capability_invoke",
                    "note": "List coordination messages without expanding tools/list.",
                },
                {
                    "capability_id": "coordination.ops.create_task.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Dot/ChatGPT callable: admit OPS order (idempotency_key required). Owner approval still required before claim.",
                },
            ]
        )
        if profile_name == "funding" or "submission" in hay or "application" in hay:
            recommended_capabilities.append(
                {
                    "capability_id": "network.device.query.v1",
                    "invoke_via": "capability_invoke",
                    "note": "For funding/opportunity research with live inventory sections when needed.",
                }
            )
    if any(
        token in hay
        for token in (
            "access one",
            "accessone",
            "buildings",
            "baires",
            "visitas",
            "edificio",
        )
    ):
        recommended_capabilities.extend(
            [
                {
                    "capability_id": "governed.catalog.products.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Certified ChatGPT catalog for Access One / Device Fabric / Second Brain.",
                },
                {
                    "capability_id": "buildings.access_one.launch.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Read-only tenant handoff; does not claim IDE/OPS sessions.",
                },
            ]
        )
    if any(
        token in hay
        for token in (
            "device fabric",
            "ag-60",
            "ag60",
            "inventario físico",
            "inventario fisico",
            "gwn",
            "proveedores físicos",
        )
    ):
        recommended_capabilities.extend(
            [
                {
                    "capability_id": "device.fabric.catalog.v1",
                    "invoke_via": "capability_invoke",
                    "note": "AG-60 providers/health; expand with route_mcp_tools(device_fabric_read).",
                },
            ]
        )
    if any(
        token in hay
        for token in (
            "second brain",
            "second_brain",
            "cognee",
            "memoria comercial",
            "enterprise brain",
        )
    ):
        recommended_capabilities.extend(
            [
                {
                    "capability_id": "memory.second_brain.contract.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Extensible capability contract (reserved search/remember IDs).",
                },
                {
                    "capability_id": "memory.second_brain.status.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Provider presence only; live recall requires owner approval.",
                },
            ]
        )
    if any(
        token in hay
        for token in (
            "network audit",
            "auditoría de red",
            "auditoria de red",
            "vlan",
            "topology",
            "topología",
            "topologia",
            "dhcp",
            "arp",
            "segmentation",
            "segmentación",
            "segmentacion",
            "switch port",
            "lldp",
            "bellini",
            "econbay",
            "icon bay",
        )
    ):
        recommended_capabilities.extend(
            [
                {
                    "capability_id": "network.device.ports.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Read-only port/PoE/VLAN fields (partial until switch port adapter is complete).",
                },
                {
                    "capability_id": "network.l2.topology.v1",
                    "invoke_via": "capability_invoke",
                    "note": "Inventory + GWN uplink/client graph; LLDP/CDP gaps listed in response.",
                },
                {
                    "capability_id": "network.segmentation.audit.v1",
                    "invoke_via": "capability_invoke",
                    "note": "SSID→VLAN and coarse segmentation signals.",
                },
                {
                    "capability_id": "network.dhcp.arp.v1",
                    "invoke_via": "capability_invoke",
                    "note": "GWN client table + fabric inventory as ARP/DHCP proxy.",
                },
            ]
        )

    return {
        "ok": True,
        "profile": profile_name,
        "selection_reason": selection_reason,
        "intent_scores": scores,
        "tenant_id": tenant_id,
        "tenant_policy": "context_only_v1",
        "max_risk": max_risk,
        "for_model": for_model,
        "tools": selected,
        "tool_count": len(selected),
        "max_tools": max_tools if max_tools is not None else profile_max_tools,
        "profile_max_tools": profile_max_tools,
        "excluded": excluded,
        "catalog_pin": profile["catalog_pin"],
        "profile_pin": profile["profile_pin"],
        "recommended_capabilities": recommended_capabilities,
        "actionability": (
            "Use capability_invoke for capabilities listed in recommended_capabilities; "
            "projected tools remain within chatgpt_compact budget."
        ),
    }
