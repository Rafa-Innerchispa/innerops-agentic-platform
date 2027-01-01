"""Governed ChatGPT entry points for InnerOS product MCP surfaces (read-only).

Certified path: ChatGPT ``chatgpt_compact`` (25 tools) + ``capability_invoke`` for
product-specific read surfaces. Does not start IDE claim workflows or mutate Access One.
"""

from __future__ import annotations

import os
from typing import Any

from inneros_core_runtime import device_fabric
from inneros_core_runtime.project_dossiers import _coordination_topology

CATALOG_VERSION = "2026.01.01"
GATEWAY_OWNER = "RAFAEL"

# Vultr cloud edge (existing gateway stack — no new gateway process).
VULTR_ATLAS_HOST = "45.32.171.62"
PUBLIC_MCP_ROUTER = "https://mcp.pcdoctor.ai/router/mcp"
PUBLIC_MCP_CLOUD = "https://mcp-cloud.pcdoctor.ai/mcp"

INTERFERENCE_POLICY = {
    "ide_ops_sessions": (
        "ChatGPT governed catalog is read-only for Access One. "
        "Do not invoke cursor_claim_ops_task / ide_ops cursor_* tools for buildings work "
        "unless Rafael opened a separate OPS order."
    ),
    "mutations": "device_fabric bind/probe writes and Access One PWA mutations are out of scope for chatgpt_compact.",
    "external_llm_spend": "No automatic Vultr Serverless Inference or OpenAI API from this catalog; local AMD/Intel first.",
}


def gateway_topology() -> dict[str, Any]:
    topo = _coordination_topology()
    vultr_mcp = os.getenv("INNEROS_VULTR_MCP_URL", "").strip() or PUBLIC_MCP_CLOUD
    return {
        "owner": GATEWAY_OWNER,
        "catalog_version": CATALOG_VERSION,
        "public_router_url": PUBLIC_MCP_ROUTER,
        "public_cloud_fallback_url": vultr_mcp,
        "vultr_atlas_host": VULTR_ATLAS_HOST,
        "coordination": topo,
        "compact_profile": "chatgpt_compact",
        "compact_tool_budget": 25,
        "ha_backends": [
            {"id": "inneros_compact", "node": "intel", "url": "http://127.0.0.1:8112/mcp"},
            {"id": "inneros_compact_amd", "node": "amd", "url": "http://100.72.153.124:8112/mcp"},
        ],
        "interference_policy": INTERFERENCE_POLICY,
    }


def product_surfaces() -> list[dict[str, Any]]:
    return [
        {
            "product_id": "access_one",
            "display_name": "Access One Buildings",
            "layer": "InnerOps",
            "repository": "Rafa-Innerchispa/inneros-buildings-access-one",
            "governance": "tenant-scoped read handoff; no IDE session side effects",
            "mcp_direct_tools_in_compact": [],
            "mcp_profile_route": "access_one_read",
            "capability_ids": [
                "governed.catalog.products.v1",
                "buildings.access_one.launch.v1",
            ],
            "oauth_scopes_minimum": ["ralfia:read"],
        },
        {
            "product_id": "device_fabric",
            "display_name": "Device Fabric AG-60",
            "layer": "InnerOps",
            "repository": "Rafa-Innerchispa/innerops-agentic-platform",
            "governance": "read-only discovery and inventory per MUTATION_POLICY",
            "mcp_direct_tools_in_compact": [
                "device_fabric_health",
                "device_fabric_get",
            ],
            "mcp_profile_route": "device_fabric_read",
            "capability_ids": [
                "governed.catalog.products.v1",
                "device.fabric.catalog.v1",
            ],
            "oauth_scopes_minimum": ["ralfia:read"],
        },
        {
            "product_id": "second_brain",
            "display_name": "Enterprise Second Brain · 30X",
            "layer": "InnerChispa",
            "repository": "Rafa-Innerchispa/inneros-autonomous-msp",
            "governance": "extensible memory contract; production recall via governed capabilities (not raw Mongo)",
            "mcp_direct_tools_in_compact": [],
            "mcp_profile_route": None,
            "capability_ids": [
                "governed.catalog.products.v1",
                "memory.second_brain.contract.v1",
                "memory.second_brain.status.v1",
            ],
            "future_capability_ids": [
                "memory.second_brain.search.v1",
                "memory.second_brain.remember.v1",
                "memory.second_brain.graph.v1",
            ],
            "oauth_scopes_minimum": ["ralfia:read", "ralfia:private_memory"],
        },
    ]


def full_catalog() -> dict[str, Any]:
    topo = gateway_topology()
    surfaces = product_surfaces()
    return {
        "ok": True,
        "catalog_version": CATALOG_VERSION,
        "gateway": topo,
        "products": surfaces,
        "chatgpt_playbook": {
            "connect_url": PUBLIC_MCP_ROUTER,
            "profile": "chatgpt_compact",
            "discover": "capability_search(query='access one'|'device fabric'|'second brain')",
            "invoke_products": "capability_invoke governed.catalog.products.v1",
            "expand_device_fabric": "route_mcp_tools(requested_profile='device_fabric_read')",
            "expand_access_one": "capability_invoke buildings.access_one.launch.v1 with tenant_id",
            "second_brain_contract": "capability_invoke memory.second_brain.contract.v1",
        },
    }


def device_fabric_catalog_summary(
    *,
    client_id: str = "",
    site_id: str = "",
) -> dict[str, Any]:
    providers = device_fabric.device_fabric_providers()
    health = device_fabric.device_fabric_health()
    out: dict[str, Any] = {
        "ok": True,
        "fabric_version": device_fabric.FABRIC_VERSION,
        "agent_id": device_fabric.AGENT_ID,
        "mutation_policy": device_fabric.MUTATION_POLICY,
        "providers": providers,
        "health": health,
        "mcp_tools_read_only": [
            "device_fabric_providers",
            "device_fabric_inventory",
            "device_fabric_get",
            "device_fabric_health",
            "device_fabric_discover",
            "device_fabric_capabilities",
        ],
        "compact_profile_tools": ["device_fabric_health", "device_fabric_get"],
        "profile_projection": "device_fabric_read",
    }
    if client_id or site_id:
        out["inventory_sample"] = device_fabric.device_fabric_inventory(
            client_id=client_id or None,
            site_id=site_id or None,
        )
    return out


def second_brain_contract() -> dict[str, Any]:
    return {
        "ok": True,
        "contract_version": "1.0.0",
        "schema_style": "capability_id + parameters_schema (MCP capability gateway)",
        "active_capabilities": [
            {
                "capability_id": "memory.second_brain.status.v1",
                "mode": "read_only",
                "description": "SDK/credential presence only; live=false unless owner approves spend.",
            },
            {
                "capability_id": "memory.second_brain.contract.v1",
                "mode": "read_only",
                "description": "This document.",
            },
        ],
        "reserved_capabilities": [
            {
                "capability_id": "memory.second_brain.search.v1",
                "mode": "read_only",
                "parameters_schema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "dataset": {"type": "string"},
                        "limit": {"type": "integer"},
                    },
                    "required": ["query"],
                },
                "implementation": "cognee recall + local Qwen3 rerank on AMD",
                "status": "reserved",
            },
            {
                "capability_id": "memory.second_brain.remember.v1",
                "mode": "mutation",
                "parameters_schema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "dataset": {"type": "string"},
                        "idempotency_key": {"type": "string"},
                    },
                    "required": ["text", "idempotency_key"],
                },
                "required_scopes": ["ralfia:memory:write"],
                "status": "reserved",
            },
            {
                "capability_id": "memory.second_brain.graph.v1",
                "mode": "read_only",
                "status": "reserved",
            },
        ],
        "credential_policy": "COGNEE_* and memory keys only via owner vault / server env — never ChatGPT headers.",
        "execution_preference": "local_model on AMD first; no new external inference without owner approval.",
    }