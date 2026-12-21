"""True OpenAI Agents API (/v1/agents & /v1/agents/sessions) self-hosted adapter for InnerOS.

Implements the official OpenAI Agents API beta (`OpenAI-Beta: agents=v1`) with
`environment: {"type": "self_hosted", ...}` for `codex exec-server` isolation,
idempotent canonical agent mapping (restricted initially to AG-45), and global
shared budget enforcement ($5.00 USD / 25 calls/day) before starting sessions.
"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from inneros_core_runtime.agents.canonical_profiles import (
    build_canonical_profile,
    build_executor_instructions,
    instructions_digest,
)
from inneros_core_runtime.openai_responses_provider import (
    BudgetExceededError,
    MissingOpenAIKeyError,
    _estimate_max_reservation_usd,
    _mongo_budget_handles,
    _release_budget_slot,
    _reserve_budget_slot,
    assist_dev,
    get_budget_status,
    resolve_openai_api_key,
)

OPENAI_AGENTS_URL = "https://api.openai.com/v1/agents"
OPENAI_AGENTS_SESSIONS_URL = "https://api.openai.com/v1/agents/sessions"
AGENTS_BETA_HEADER = "agents=v1"
COL_OPENAI_AGENTS = "inneros_openai_agents"
ALLOWLISTED_EXTERNAL_AGENTS = {"AG-45"}
ISOLATED_WORKSPACE_ROOT = Path("/home/rlopez/inneros/inneros_core/var/local_execution/worktrees")


def _agents_collection():
    state_col, _ = _mongo_budget_handles()
    if state_col is None:
        return None
    return state_col.database[COL_OPENAI_AGENTS]


def _validate_isolated_workspace(workspace_dir: str) -> str:
    resolved = Path(workspace_dir).resolve()
    root = ISOLATED_WORKSPACE_ROOT.resolve()
    if not str(resolved).startswith(str(root) + "/") and resolved != root:
        raise ValueError(f"Workspace must stay inside isolated root {root}: {resolved}")
    return str(resolved)


def _agents_api_request(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    transport: Callable[[urllib.request.Request, int], dict[str, Any]] | None = None,
    timeout: int = 20,
) -> dict[str, Any]:
    key = resolve_openai_api_key()
    if not key:
        raise MissingOpenAIKeyError("OpenAI API key missing in Owner Vault (category='openai', key='api_key')")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "OpenAI-Beta": AGENTS_BETA_HEADER,
        },
        method=method,
    )
    if transport is not None:
        return transport(req, timeout)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def probe_agents_api_access(
    transport: Callable[[urllib.request.Request, int], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read-only verification of /v1/agents and /v1/agents/sessions with OpenAI-Beta: agents=v1."""
    agents_list = _agents_api_request(f"{OPENAI_AGENTS_URL}?limit=5", method="GET", transport=transport)
    sessions_list = _agents_api_request(f"{OPENAI_AGENTS_SESSIONS_URL}?limit=5", method="GET", transport=transport)
    return {
        "ok": True,
        "beta_header": AGENTS_BETA_HEADER,
        "agents_count": len(agents_list.get("data") or []),
        "sessions_count": len(sessions_list.get("data") or []),
    }


def register_or_update_agent_definition(
    agent_id: str,
    *,
    openai_model: str = "gpt-4.1-mini",
    sync_external: bool = False,
    transport: Callable[[urllib.request.Request, int], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Idempotently register/update a canonical InnerOS agent (currently AG-45 only) in Agents API."""
    prof = build_canonical_profile(agent_id)
    canon_id = prof["identity"]["agent_id"]
    if canon_id not in ALLOWLISTED_EXTERNAL_AGENTS:
        raise PermissionError(f"Only {sorted(ALLOWLISTED_EXTERNAL_AGENTS)} are allowlisted for external Agents API")
    if "codex" in openai_model.lower():
        raise ValueError("Codex models are disabled by organization policy.")

    instructions = build_executor_instructions(canon_id)
    digest = instructions_digest(canon_id)
    now = datetime.now(timezone.utc).isoformat()

    existing = query_agent_definition(canon_id)
    external_agent_id = existing.get("external_agent_id") if existing else None

    if sync_external:
        body = {
            "name": f"inneros-{canon_id.lower()}",
            "model": openai_model,
            "instructions": instructions,
            "metadata": {
                "inneros_agent_id": canon_id,
                "domain": prof["identity"]["domain"],
                "instructions_sha256": digest,
                "execution_mode": "self_hosted",
            },
        }
        if external_agent_id:
            resp = _agents_api_request(
                f"{OPENAI_AGENTS_URL}/{external_agent_id}",
                method="POST",
                payload=body,
                transport=transport,
            )
        else:
            resp = _agents_api_request(OPENAI_AGENTS_URL, method="POST", payload=body, transport=transport)
        external_agent_id = resp.get("id") or external_agent_id

    doc = {
        "inneros_agent_id": canon_id,
        "external_agent_id": external_agent_id,
        "display_name": prof["identity"]["display_name"],
        "domain": prof["identity"]["domain"],
        "instructions_sha256": digest,
        "instructions": instructions,
        "execution_mode": "self_hosted",
        "local_default_model": prof["execution_policy"]["default_model"],
        "openai_escalation_model": openai_model,
        "permissions": {
            "mcp_profile": prof["permissions"]["mcp_profile"],
            "allow_prod_mutation": False,
            "isolated_workspace_root": str(ISOLATED_WORKSPACE_ROOT),
        },
        "updated_at": now,
    }
    col = _agents_collection()
    if col is not None:
        col.update_one(
            {"inneros_agent_id": canon_id},
            {"$set": doc, "$setOnInsert": {"created_at": now}},
            upsert=True,
        )
    return {"ok": True, "idempotent_reused": bool(existing), "definition": doc}


def query_agent_definition(agent_id: str) -> dict[str, Any] | None:
    prof = build_canonical_profile(agent_id)
    col = _agents_collection()
    if col is not None:
        return col.find_one({"inneros_agent_id": prof["identity"]["agent_id"]}, {"_id": 0})
    return None


def prepare_self_hosted_session_spec(
    agent_id: str,
    workspace_directory: str,
    *,
    openai_model: str = "gpt-4.1-mini",
    max_output_tokens: int = 512,
) -> dict[str, Any]:
    """Build a bounded, budget-checked self_hosted Agents API session spec without spending external credits."""
    prof = build_canonical_profile(agent_id)
    canon_id = prof["identity"]["agent_id"]
    if canon_id not in ALLOWLISTED_EXTERNAL_AGENTS:
        raise PermissionError(f"Agent {canon_id} not allowlisted for external sessions")
    safe_ws = _validate_isolated_workspace(workspace_directory)
    instructions = build_executor_instructions(canon_id)
    budget = get_budget_status()
    return {
        "ok": True,
        "endpoint": OPENAI_AGENTS_SESSIONS_URL,
        "beta_header": AGENTS_BETA_HEADER,
        "payload": {
            "agent": {
                "model": openai_model,
                "instructions": instructions,
            },
            "environment": {
                "type": "self_hosted",
                "workspace_directory": safe_ws,
            },
        },
        "executor_command_template": "codex exec-server --remote <REMOTE_URL> --environment-id <ENVIRONMENT_ID>",
        "governance": {
            "inneros_agent_id": canon_id,
            "instructions_sha256": instructions_digest(canon_id),
            "allow_prod_mutation": False,
            "max_output_tokens": max_output_tokens,
            "budget_status": budget,
            "requires_owner_authorization": True,
        },
    }


def start_self_hosted_session(
    agent_id: str,
    workspace_directory: str,
    *,
    owner_authorized: bool = False,
    openai_model: str = "gpt-4.1-mini",
    max_output_tokens: int = 512,
    transport: Callable[[urllib.request.Request, int], dict[str, Any]] | None = None,
    budget_db_path: Path | None = None,
) -> dict[str, Any]:
    """Start an Agents API self_hosted session only when explicitly owner_authorized and within global budget."""
    if not owner_authorized:
        raise PermissionError("External Agents API session requires explicit owner_authorized=True")
    spec = prepare_self_hosted_session_spec(
        agent_id,
        workspace_directory,
        openai_model=openai_model,
        max_output_tokens=max_output_tokens,
    )
    max_reserved = _estimate_max_reservation_usd(
        openai_model,
        spec["payload"]["agent"]["instructions"],
        "",
        max_output_tokens,
    )
    slot_ref = _reserve_budget_slot(f"agents_api:{agent_id}", openai_model, max_reserved, budget_db_path)
    try:
        sess = _agents_api_request(
            OPENAI_AGENTS_SESSIONS_URL,
            method="POST",
            payload=spec["payload"],
            transport=transport,
        )
    except Exception:
        _release_budget_slot(slot_ref, budget_db_path)
        raise
    env_info = sess.get("environment") or {}
    return {
        "ok": True,
        "session_id": sess.get("id"),
        "environment_id": env_info.get("id"),
        "remote_url": env_info.get("remote_url"),
        "reserved_max_usd": max_reserved,
    }


def run_agent_session(
    agent_id: str,
    prompt: str,
    *,
    escalate: bool = False,
    openai_model: str = "gpt-4.1-mini",
    max_output_tokens: int = 256,
    transport: Callable[[urllib.request.Request, int], dict[str, Any]] | None = None,
    budget_db_path: Path | None = None,
) -> dict[str, Any]:
    """Local-first Qwen AMD execution using canonical instructions; external escalation only if explicitly authorized."""
    prof = build_canonical_profile(agent_id)
    instructions = build_executor_instructions(agent_id)
    res = assist_dev(
        f"{instructions}\n\nTask:\n{prompt}",
        project=f"agent:{prof['identity']['agent_id'].lower()}",
        escalate=escalate,
        openai_model=openai_model,
        max_output_tokens=max_output_tokens,
        transport=transport,
        budget_db_path=budget_db_path,
    )
    return {
        "ok": bool(res.get("ok")),
        "inneros_agent_id": prof["identity"]["agent_id"],
        "instructions_sha256": instructions_digest(prof["identity"]["agent_id"]),
        "execution_mode": "self_hosted",
        "provider": res.get("provider"),
        "model": res.get("model"),
        "response_id": res.get("response_id"),
        "text": res.get("text"),
        "estimated_cost_usd": res.get("estimated_cost_usd", 0.0),
    }
