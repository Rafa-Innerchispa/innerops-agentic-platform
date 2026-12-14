"""Canonical agent profile, instruction, and A2A Agent Card generator for InnerOS.

Derives runtime instructions and A2A Agent Cards from a single canonical source
(AGENT_CATALOG + POOL_RUNNERS + metadata), keeping personality, permissions,
memory, and execution policy cleanly separated without exposing secrets.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from inneros_core_runtime.agents import agent_catalog
from inneros_core_runtime.openai_responses_provider import DEFAULT_QWEN_MODEL

_STATIC_A2A_AGENTS: dict[str, dict[str, str]] = {
    "browser-qa": {"display_name": "Browser QA", "role": "Playwright/Chromium responsive QA", "domain": "qa"},
    "codex-repair": {"display_name": "Codex Repair", "role": "Bounded code repair lane", "domain": "dev"},
    "inneros-orchestrator": {"display_name": "InnerOS Orchestrator", "role": "Root coordination alias", "domain": "platform"},
    "integration-guardian": {"display_name": "Integration Guardian", "role": "CI/GitHub/SHA release verification", "domain": "ops"},
    "qwen-coding": {"display_name": "Qwen Coding", "role": "Local AMD Qwen3-Coder 30B worker", "domain": "dev"},
}

_SENSITIVE_MARKERS = ("sk-", "aiza", "ntn_", "secret", "password", "token")


def _pool_dir_map() -> dict[str, str]:
    root = Path(os.getenv("INNEROS_AGENTS_POOL", str(Path(__file__).resolve().parents[3] / "agents_pool")))
    if not root.is_dir():
        return {}
    return {p.name.split("_")[0].upper(): p.name for p in root.iterdir() if p.is_dir()}


def _runner_keys() -> set[str]:
    try:
        from inneros_core_runtime import pool_agent_runners
        return set(pool_agent_runners.POOL_RUNNERS.keys())
    except Exception:
        return set()


def build_canonical_profile(agent_id: str) -> dict[str, Any]:
    """Build single canonical versioned profile separating identity, personality, permissions, memory, and execution."""
    raw = str(agent_id or "").strip()
    norm = raw.upper() if raw.upper().startswith("AG-") else raw.lower()
    cat = agent_catalog.AGENT_CATALOG.get(norm)
    static_meta = _STATIC_A2A_AGENTS.get(norm)
    if cat is None and static_meta is None:
        raise KeyError(f"Unknown canonical agent_id: {agent_id}")

    meta = cat or static_meta or {}
    runners = _runner_keys()
    pools = _pool_dir_map()
    has_runner = norm in runners
    has_pool = norm in pools

    if norm == "AG-25":
        executor_type = "orchestrator_ralfia_dispatch"
    elif has_runner:
        executor_type = "pool_runner_deterministic"
    elif cat is not None:
        executor_type = "specialized_module_or_local_dispatch"
    else:
        executor_type = "a2a_static_lane"

    display_name = str(meta.get("display_name") or norm)
    role = str(meta.get("role") or "InnerOS agent")
    domain = str(meta.get("domain") or "platform")

    return {
        "schema": "inneros.agent_profile.v1",
        "agent_id": norm,
        "identity": {
            "agent_id": norm,
            "display_name": display_name,
            "role": role,
            "domain": domain,
            "is_root_orchestrator": norm == "AG-25",
            "pool_dir": pools.get(norm),
        },
        "personality": {
            "tone": "concise, evidence-based, deterministic",
            "instructions": (
                f"You are {display_name} ({norm}), responsible for: {role} (domain: {domain}). "
                "Operate local-first on Qwen AMD, verify real outputs before claiming PASS, "
                "and never expose secrets, tokens, or private user data."
            ),
            "historical_yaml_only": has_pool,
        },
        "permissions": {
            "entry_tool": meta.get("entry_tool") or "invoke_agent",
            "mcp_profile": meta.get("mcp_profile") or "chatgpt_compact",
            "task_kind": meta.get("task_kind"),
            "allow_external_escalation": False,
            "allow_prod_mutation": False,
        },
        "memory": {
            "shared_store": "mongo:pcdoctor_swarm",
            "bootstrap": "universal_bootstrap",
            "secrets_source": "owner_vault_only",
        },
        "execution_policy": {
            "executor_type": executor_type,
            "has_pool_runner": has_runner,
            "default_model": DEFAULT_QWEN_MODEL,
            "local_first": True,
            "external_budget_guard": "openai_responses_provider",
        },
    }


def build_executor_instructions(agent_id: str) -> str:
    """Generate runtime executor instructions directly from the canonical profile."""
    prof = build_canonical_profile(agent_id)
    ident = prof["identity"]
    pers = prof["personality"]
    perm = prof["permissions"]
    exe = prof["execution_policy"]
    return (
        f"[{ident['agent_id']} · {ident['display_name']}] {pers['instructions']} "
        f"Entry={perm['entry_tool']} | Profile={perm['mcp_profile']} | "
        f"Executor={exe['executor_type']} | Model={exe['default_model']} (local_first={exe['local_first']})."
    )


def build_canonical_a2a_card(agent_id: str, protocol_version: str = "1.0", bridge_version: str = "1.2.0") -> dict[str, Any]:
    """Generate sanitized A2A Agent Card from canonical profile (no secrets/private fields)."""
    prof = build_canonical_profile(agent_id)
    ident = prof["identity"]
    perm = prof["permissions"]
    exe = prof["execution_policy"]
    card = {
        "name": ident["display_name"],
        "description": ident["role"],
        "url": f"inneros://a2a/{ident['agent_id'].lower()}",
        "version": bridge_version,
        "protocolVersion": protocol_version,
        "skills": [{"id": str(perm.get("task_kind") or ident["domain"]), "name": ident["display_name"], "description": ident["role"]}],
        "metadata": {
            "agent_id": ident["agent_id"],
            "domain": ident["domain"],
            "entry_tool": perm["entry_tool"],
            "mcp_profile": perm["mcp_profile"],
            "executor_type": exe["executor_type"],
            "default_model": exe["default_model"],
            "local_first": True,
            "root_orchestrator": ident["is_root_orchestrator"],
            "canonical_schema": prof["schema"],
        },
    }
    serialized = str(card).lower()
    if any(m in serialized for m in _SENSITIVE_MARKERS):
        raise ValueError("Refusing to emit Agent Card containing sensitive marker")
    return card


def audit_all_agents(a2a_ids: list[str] | None = None) -> list[dict[str, Any]]:
    """Produce real runtime inventory across all 61 A2A agents + catalog."""
    ids = list(a2a_ids or [])
    if not ids:
        ids = sorted(set(agent_catalog.AGENT_CATALOG.keys()) | set(_STATIC_A2A_AGENTS.keys()))
    rows: list[dict[str, Any]] = []
    for aid in ids:
        prof = build_canonical_profile(aid)
        rows.append(
            {
                "agent_id": prof["identity"]["agent_id"],
                "display_name": prof["identity"]["display_name"],
                "domain": prof["identity"]["domain"],
                "executor_type": prof["execution_policy"]["executor_type"],
                "has_pool_runner": prof["execution_policy"]["has_pool_runner"],
                "historical_yaml_only": prof["personality"]["historical_yaml_only"],
                "default_model": prof["execution_policy"]["default_model"],
                "mcp_profile": prof["permissions"]["mcp_profile"],
            }
        )
    return rows
