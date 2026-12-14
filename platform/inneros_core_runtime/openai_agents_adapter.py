"""Self-hosted OpenAI Agents/Responses adapter linked to canonical InnerOS agent IDs.

Uses the single corporate OpenAI API key from Owner Vault, enforces global shared
budget before starting external sessions, and keeps Qwen AMD local-first.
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
)
from inneros_core_runtime.openai_responses_provider import (
    _mongo_budget_handles,
    assist_dev,
    get_budget_status,
    resolve_openai_api_key,
)

OPENAI_CONVERSATIONS_URL = "https://api.openai.com/v1/conversations"
COL_OPENAI_AGENTS = "inneros_openai_agents"


def _agents_collection():
    state_col, _ = _mongo_budget_handles()
    if state_col is None:
        return None
    return state_col.database[COL_OPENAI_AGENTS]


def register_or_update_agent_definition(
    agent_id: str,
    *,
    openai_model: str = "gpt-4.1-mini",
    sync_external_conversation: bool = False,
    transport: Callable[[urllib.request.Request, int], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Create/update a canonical InnerOS agent definition for self-hosted OpenAI Agents/Responses use."""
    prof = build_canonical_profile(agent_id)
    instructions = build_executor_instructions(agent_id)
    now = datetime.now(timezone.utc).isoformat()
    external_conv_id = None

    if sync_external_conversation:
        key = resolve_openai_api_key()
        if not key:
            raise RuntimeError("Missing OpenAI key in Owner Vault")
        payload = {
            "metadata": {
                "inneros_agent_id": prof["identity"]["agent_id"],
                "domain": prof["identity"]["domain"],
                "mode": "self_hosted",
            }
        }
        req = urllib.request.Request(
            OPENAI_CONVERSATIONS_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            method="POST",
        )
        if transport is not None:
            resp_data = transport(req, 20)
        else:
            with urllib.request.urlopen(req, timeout=20) as r:
                resp_data = json.loads(r.read().decode("utf-8"))
        external_conv_id = resp_data.get("id")

    doc = {
        "inneros_agent_id": prof["identity"]["agent_id"],
        "display_name": prof["identity"]["display_name"],
        "domain": prof["identity"]["domain"],
        "instructions": instructions,
        "execution_mode": "self_hosted",
        "local_default_model": prof["execution_policy"]["default_model"],
        "openai_escalation_model": openai_model,
        "external_conversation_id": external_conv_id,
        "updated_at": now,
    }
    col = _agents_collection()
    if col is not None:
        col.update_one(
            {"inneros_agent_id": doc["inneros_agent_id"]},
            {"$set": doc, "$setOnInsert": {"created_at": now}},
            upsert=True,
        )
    return {"ok": True, "definition": doc}


def query_agent_definition(agent_id: str) -> dict[str, Any] | None:
    prof = build_canonical_profile(agent_id)
    col = _agents_collection()
    if col is not None:
        found = col.find_one({"inneros_agent_id": prof["identity"]["agent_id"]}, {"_id": 0})
        if found:
            return found
    return None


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
    """Execute a canonical agent session: Qwen AMD local-first, budget-guarded OpenAI escalation only if authorized."""
    prof = build_canonical_profile(agent_id)
    instructions = build_executor_instructions(agent_id)
    budget_before = get_budget_status(budget_db_path)
    full_prompt = f"{instructions}\n\nTask:\n{prompt}"
    res = assist_dev(
        full_prompt,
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
        "execution_mode": "self_hosted",
        "provider": res.get("provider"),
        "model": res.get("model"),
        "response_id": res.get("response_id"),
        "text": res.get("text"),
        "estimated_cost_usd": res.get("estimated_cost_usd", 0.0),
        "budget_before": budget_before,
    }
