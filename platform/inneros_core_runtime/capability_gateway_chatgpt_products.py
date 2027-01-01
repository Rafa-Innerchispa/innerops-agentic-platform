"""Governed product catalog capabilities for ChatGPT (Access One, Device Fabric, Second Brain)."""

from __future__ import annotations

import asyncio
from typing import Any

from inneros_core_runtime.capability_gateway import register_capability
from inneros_core_runtime import chatgpt_governed_catalog as ggc
from inneros_buildings_bridge.launch_context import resolve_access_one_launch


def _principal_id(context: dict[str, Any], parameters: dict[str, Any]) -> str:
    return str(
        parameters.get("principal_id")
        or context.get("sub")
        or context.get("principal_id")
        or "chatgpt_governed"
    ).strip()


GOVERNED_CATALOG_MANIFEST: dict[str, Any] = {
    "capability_id": "governed.catalog.products.v1",
    "version": "1.0.0",
    "title": "ChatGPT governed product MCP catalog",
    "domain": "governance",
    "risk_class": "low",
    "mode": "read_only",
    "description": (
        "Lists certified ChatGPT paths for Access One, Device Fabric AG-60, and Second Brain "
        "without expanding chatgpt_compact tool budget."
    ),
    "keywords": [
        "chatgpt",
        "governed",
        "catalog",
        "access one",
        "buildings",
        "device fabric",
        "ag-60",
        "second brain",
        "mcp",
        "vultr",
    ],
    "parameters_schema": {"type": "object", "properties": {}},
    "required_scopes": ["ralfia:read"],
}


def governed_catalog_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    _ = parameters, context
    return ggc.full_catalog()


ACCESS_ONE_LAUNCH_MANIFEST: dict[str, Any] = {
    "capability_id": "buildings.access_one.launch.v1",
    "version": "1.0.0",
    "title": "Access One tenant launch handoff (read-only)",
    "domain": "buildings",
    "risk_class": "low",
    "mode": "read_only",
    "description": (
        "Resolve Access One module launch context for a tenant. Does not claim OPS tasks or "
        "mutate buildings runtime."
    ),
    "keywords": ["access one", "buildings", "baires", "tenant", "launch", "handoff"],
    "parameters_schema": {
        "type": "object",
        "properties": {
            "tenant_id": {"type": "string"},
            "requested_tenant_id": {"type": "string"},
            "principal_id": {"type": "string"},
        },
        "required": ["tenant_id"],
    },
    "required_scopes": ["ralfia:read"],
}


def access_one_launch_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    tenant_id = str(parameters.get("tenant_id") or "").strip()
    if not tenant_id:
        return {"ok": False, "error": "tenant_id_required"}
    principal_id = _principal_id(context, parameters)
    out = resolve_access_one_launch(
        principal_id=principal_id,
        tenant_id=tenant_id,
        requested_tenant_id=str(parameters.get("requested_tenant_id") or "").strip() or None,
    )
    return {
        **out,
        "governance": {
            "read_only": True,
            "ide_ops_interference": "forbidden_without_ops_order",
            "owner": ggc.GATEWAY_OWNER,
        },
    }


DEVICE_FABRIC_CATALOG_MANIFEST: dict[str, Any] = {
    "capability_id": "device.fabric.catalog.v1",
    "version": "1.0.0",
    "title": "Device Fabric AG-60 governed catalog",
    "domain": "device_fabric",
    "risk_class": "low",
    "mode": "read_only",
    "description": "Providers, health, and read-only MCP tool map for AG-60.",
    "keywords": [
        "device fabric",
        "ag-60",
        "inventory",
        "providers",
        "gwn",
        "hikvision",
        "discovery",
    ],
    "parameters_schema": {
        "type": "object",
        "properties": {
            "client_id": {"type": "string"},
            "site_id": {"type": "string"},
        },
    },
    "required_scopes": ["ralfia:read"],
}


def device_fabric_catalog_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    _ = context
    return ggc.device_fabric_catalog_summary(
        client_id=str(parameters.get("client_id") or "").strip(),
        site_id=str(parameters.get("site_id") or "").strip(),
    )


SECOND_BRAIN_CONTRACT_MANIFEST: dict[str, Any] = {
    "capability_id": "memory.second_brain.contract.v1",
    "version": "1.0.0",
    "title": "Second Brain extensible memory contract",
    "domain": "memory",
    "risk_class": "low",
    "mode": "read_only",
    "description": "Versioned capability contract for Second Brain (active + reserved IDs).",
    "keywords": ["second brain", "memory", "cognee", "contract", "enterprise"],
    "parameters_schema": {"type": "object", "properties": {}},
    "required_scopes": ["ralfia:read"],
}


def second_brain_contract_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    _ = parameters, context
    return ggc.second_brain_contract()


SECOND_BRAIN_STATUS_MANIFEST: dict[str, Any] = {
    "capability_id": "memory.second_brain.status.v1",
    "version": "1.0.0",
    "title": "Second Brain provider status (no live cloud recall)",
    "domain": "memory",
    "risk_class": "low",
    "mode": "read_only",
    "description": "Reports Cognee SDK/credential presence without live=true cloud calls.",
    "keywords": ["second brain", "cognee", "status", "memory"],
    "parameters_schema": {
        "type": "object",
        "properties": {"live": {"type": "boolean"}},
    },
    "required_scopes": ["ralfia:read"],
}


def second_brain_status_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    _ = context
    if bool(parameters.get("live")):
        return {
            "ok": False,
            "error": "live_recall_requires_owner_approval",
            "hint": "Use memory.second_brain.search.v1 when implemented with explicit owner gate.",
        }
    from raphiia_openai import cognee_provider

    status = asyncio.run(cognee_provider.status())
    return {
        "ok": True,
        "capability": "memory.second_brain.status.v1",
        "live": False,
        "provider_status": status,
        "execution_preference": "local AMD / owner vault; no automatic external inference",
    }


def register_chatgpt_product_capabilities() -> int:
    register_capability(GOVERNED_CATALOG_MANIFEST, governed_catalog_handler)
    register_capability(ACCESS_ONE_LAUNCH_MANIFEST, access_one_launch_handler)
    register_capability(DEVICE_FABRIC_CATALOG_MANIFEST, device_fabric_catalog_handler)
    register_capability(SECOND_BRAIN_CONTRACT_MANIFEST, second_brain_contract_handler)
    register_capability(SECOND_BRAIN_STATUS_MANIFEST, second_brain_status_handler)
    return 5