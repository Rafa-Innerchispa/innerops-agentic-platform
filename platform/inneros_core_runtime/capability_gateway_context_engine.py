"""Context engine / dossier / IDE continuity — callable via capability_invoke (not MCP tool surface)."""

from __future__ import annotations

from typing import Any, Callable

from inneros_core_runtime.capability_gateway import register_capability


def _manifest(
    capability_id: str,
    *,
    title: str,
    description: str,
    keywords: list[str],
    mode: str,
    risk_class: str,
    properties: dict[str, Any],
    required: list[str] | None = None,
    required_scopes: list[str] | None = None,
    domain: str = "coordination",
) -> dict[str, Any]:
    return {
        "capability_id": capability_id,
        "version": "1.0.0",
        "title": title,
        "domain": domain,
        "risk_class": risk_class,
        "mode": mode,
        "description": description,
        "keywords": keywords,
        "parameters_schema": {
            "type": "object",
            "properties": properties,
            "required": required or [],
        },
        "required_scopes": required_scopes or ["ralfia:read"],
    }


def _handler(fn: Callable[..., dict[str, Any]]) -> Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]:
    def _wrapped(parameters: dict[str, Any], _context: dict[str, Any]) -> dict[str, Any]:
        return fn(**parameters)

    return _wrapped


def register_context_engine_capabilities() -> int:
    from inneros_core_runtime import agent_context_bootstrap as acb
    from inneros_core_runtime import ide_agent_fabric as iaf
    from inneros_core_runtime import project_dossiers as pd
    from inneros_core_runtime import ops_executor_handoff as oeh
    from inneros_core_runtime import universal_memory as um

    specs: list[tuple[dict[str, Any], Callable[..., dict[str, Any]]]] = [
        (
            _manifest(
                um.CAPABILITY_ID,
                title="Universal Memory snapshot",
                description=(
                    "Consolidated read-only state: ops, lanes, leases, checkpoints, capacity. "
                    "Same truth as Mongo/Temporal; inbox is not authority."
                ),
                keywords=[
                    "universal_memory",
                    "get_coordination_live",
                    "continuity",
                    "ops",
                    "checkpoint",
                ],
                mode="read_only",
                risk_class="low",
                properties={
                    "task_id": {"type": "string"},
                    "include_capacity": {"type": "boolean"},
                    "ops_limit": {"type": "integer"},
                },
            ),
            um.snapshot,
        ),
        (
            _manifest(
                "ops.executor.handoff.v1",
                title="Handoff OPS to another IDE executor",
                description=(
                    "Release current claim_token (fenced) and queue same ops for another provider. "
                    "Requires valid from_provider claim_token."
                ),
                    keywords=["handoff", "claim_token", "cursor", "codex", "antigravity", "meta", "muse", "executor"],
                mode="mutation",
                risk_class="medium",
                properties={
                    "from_provider": {"type": "string"},
                    "to_provider": {"type": "string"},
                    "task_id": {"type": "string"},
                    "claim_token": {"type": "string"},
                    "reason": {"type": "string"},
                },
                required=["from_provider", "to_provider", "task_id", "claim_token"],
                required_scopes=["ralfia:write", "ralfia:agents"],
            ),
            oeh.handoff_ops_task,
        ),
        (
            _manifest(
                "project.handoff.get.v1",
                title="Project handoff package (read-only)",
                description="Same as MCP get_project_handoff — dossier + open OPS for IDE/ChatGPT without expanding compact.",
                keywords=["get_project_handoff", "handoff", "dossier", "project", "context"],
                mode="read_only",
                risk_class="low",
                properties={
                    "project_id": {"type": "string"},
                    "ops_limit": {"type": "integer"},
                },
                required=["project_id"],
            ),
            pd.get_project_handoff,
        ),
        (
            _manifest(
                "project.dossier.upsert.v1",
                title="Upsert project dossier (Mongo Intel)",
                description="Same as MCP upsert_project_dossier — compact rolling memory for multi-IDE continuity.",
                keywords=["upsert_project_dossier", "dossier", "summary", "rolling_context"],
                mode="mutation",
                risk_class="medium",
                properties={
                    "project_id": {"type": "string"},
                    "summary": {"type": "string"},
                    "rolling_context": {"type": "string"},
                    "display_name": {"type": "string"},
                    "active_blockers": {"type": "array", "items": {"type": "string"}},
                    "repos": {"type": "array", "items": {"type": "string"}},
                    "notion_page_url": {"type": "string"},
                    "preferred_execution_tier": {"type": "string"},
                    "local_agent_notes": {"type": "string"},
                    "external_agent_notes": {"type": "string"},
                    "actor": {"type": "string"},
                },
                required=["project_id"],
                required_scopes=["ralfia:write"],
            ),
            pd.upsert_project_dossier,
        ),
        (
            _manifest(
                "coordination.topology.get.v1",
                title="Coordination topology snapshot",
                description="Same as MCP get_coordination_topology — where MCP/Mongo/Vultr mirror run today.",
                keywords=["get_coordination_topology", "topology", "mcp", "mongo", "vultr"],
                mode="read_only",
                risk_class="low",
                properties={},
            ),
            lambda **_: {"ok": True, "topology": pd._coordination_topology()},
        ),
        (
            _manifest(
                acb.CAPABILITY_ID,
                title="Agent context bootstrap",
                description="Universal continuity package (task-scoped). Same as MCP agent_context_bootstrap.",
                keywords=["agent_context_bootstrap", "bootstrap", "context", "checkpoint"],
                mode="read_only",
                risk_class="low",
                properties={
                    "agent_id": {"type": "string"},
                    "task_id": {"type": "string"},
                    "project_id": {"type": "string"},
                    "repo": {"type": "string"},
                    "context_budget_chars": {"type": "integer"},
                },
                required=["agent_id"],
            ),
            acb.bootstrap,
        ),
        (
            _manifest(
                acb.UPDATE_CAPABILITY_ID,
                title="Agent context update (mid-session)",
                description=(
                    "Refresh task-scoped context for active IDE/OPS sessions. "
                    "Same as MCP agent_context_update; persists payload.agent_context_markdown."
                ),
                keywords=["agent_context_update", "context", "refresh", "review", "ide"],
                mode="mutation",
                risk_class="low",
                properties={
                    "agent_id": {"type": "string"},
                    "task_id": {"type": "string"},
                    "project_id": {"type": "string"},
                    "repo": {"type": "string"},
                    "session_ref": {"type": "string"},
                    "reason": {"type": "string"},
                    "persist_ops": {"type": "boolean"},
                    "sync_ide_session": {"type": "boolean"},
                    "context_budget_chars": {"type": "integer"},
                },
                required=["agent_id"],
                required_scopes=["ralfia:read", "ralfia:write"],
            ),
            acb.update_session_context,
        ),
        (
            _manifest(
                "agent.context.checkpoint.v1",
                title="Agent context checkpoint",
                description="Incremental phase checkpoint. Same as MCP agent_context_checkpoint.",
                keywords=["agent_context_checkpoint", "checkpoint", "next_action", "resume"],
                mode="mutation",
                risk_class="medium",
                properties={
                    "agent_id": {"type": "string"},
                    "task_id": {"type": "string"},
                    "phase": {"type": "string"},
                    "status": {"type": "string"},
                    "next_action": {"type": "string"},
                    "project_id": {"type": "string"},
                    "repo": {"type": "string"},
                    "files_touched": {"type": "array", "items": {"type": "string"}},
                    "blockers": {"type": "array", "items": {"type": "string"}},
                    "notes": {"type": "string"},
                    "quality_score": {"type": "number"},
                    "provider_usage": {"type": "object"},
                },
                required=["agent_id", "task_id", "phase", "status", "next_action"],
                required_scopes=["ralfia:write"],
            ),
            acb.save_checkpoint,
        ),
        (
            _manifest(
                iaf.CAPABILITY_RESUME,
                title="Resume OPS task (IDE phrase)",
                description="Same as MCP inneros_resume_ops_task — one phrase for Antigravity/Cursor/Codex/Meta.",
                keywords=["inneros_resume_ops_task", "resume", "ops_task", "ide"],
                mode="read_only",
                risk_class="low",
                properties={
                    "task_id": {"type": "string"},
                    "agent_id": {"type": "string"},
                    "local_first": {"type": "boolean"},
                    "host": {"type": "string"},
                    "node": {"type": "string"},
                    "ide_surface": {"type": "string"},
                    "windows_host_id": {"type": "string"},
                },
                required=["task_id"],
                required_scopes=["ralfia:read", "ralfia:agents"],
            ),
            iaf.resume_ops_task,
        ),
        (
            _manifest(
                "ide.work_session.register.v1",
                title="Register IDE work session",
                description="Same as MCP register_ide_work_session — track laptop/Intel/AMD/Windows session on a project.",
                keywords=["register_ide_work_session", "ide", "session", "fabric"],
                mode="mutation",
                risk_class="medium",
                properties={
                    "agent_id": {"type": "string"},
                    "project_id": {"type": "string"},
                    "task_id": {"type": "string"},
                    "repo": {"type": "string"},
                    "host": {"type": "string"},
                    "node": {"type": "string"},
                    "ide_surface": {"type": "string"},
                    "windows_host_id": {"type": "string"},
                },
                required=["agent_id"],
                required_scopes=["ralfia:write"],
            ),
            iaf.register_ide_work_session,
        ),
    ]

    for manifest, fn in specs:
        register_capability(manifest, _handler(fn))
    return len(specs)