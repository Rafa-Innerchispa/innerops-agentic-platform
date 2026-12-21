"""OPS admission capabilities for MCP Small / Dot callable registry (not Alexa voice)."""

from __future__ import annotations

from typing import Any

from inneros_core_runtime.capability_gateway import register_capability

MANIFEST: dict[str, Any] = {
    "capability_id": "coordination.ops.create_task.v1",
    "version": "1.0.0",
    "title": "Create formal OPS task (Dot / ChatGPT callable)",
    "domain": "coordination",
    "risk_class": "high",
    "mode": "mutation",
    "description": (
        "Admit one OPS order to Temporal/Mongo. Same path as MCP tool create_ops_task. "
        "External IDE agents require separate owner approval (ntfy/Alexa/Telegram) before claim. "
        "Pass execution_node (intel|amd|auto), optional repo, and idempotency_key."
    ),
    "keywords": [
        "create_ops_task",
        "ops_task",
        "ops",
        "order",
        "antigravity",
        "codex",
        "cursor",
        "dot",
        "chatgpt",
        "execution_node",
        "worktree",
        "idempotency",
    ],
    "parameters_schema": {
        "type": "object",
        "properties": {
            "assignee": {"type": "string"},
            "title": {"type": "string"},
            "objective": {"type": "string"},
            "checklist": {"type": "array", "items": {"type": "string"}},
            "evidence_required": {"type": "array", "items": {"type": "string"}},
            "priority": {"type": "string"},
            "from_agent": {"type": "string"},
            "correlation_id": {"type": "string"},
            "project_id": {"type": "string"},
            "related_project": {"type": "string"},
            "repo": {"type": "string"},
            "base_ref": {"type": "string"},
            "work_branch": {"type": "string"},
            "task_class": {"type": "string"},
            "execution_lane": {"type": "string"},
            "execution_node": {"type": "string"},
            "preferred_provider": {"type": "string"},
            "preferred_model": {"type": "string"},
            "idempotency_key": {"type": "string"},
            "conversation_ref": {"type": "string"},
            "source_message_id": {"type": "string"},
            "payload": {"type": "object"},
        },
        "required": ["assignee", "title", "idempotency_key"],
    },
    "required_scopes": ["ralfia:write"],
}


def coordination_ops_create_task_handler(
    parameters: dict[str, Any],
    context: dict[str, Any],
) -> dict[str, Any]:
    from inneros_core_runtime import coordination_live as icl

    assignee = str(parameters.get("assignee") or "").strip()
    title = str(parameters.get("title") or "").strip()
    idem = str(parameters.get("idempotency_key") or "").strip()
    if not assignee or not title:
        return {"ok": False, "error": "assignee_and_title_required"}
    if not idem:
        return {"ok": False, "error": "idempotency_key_required"}
    from_agent = str(parameters.get("from_agent") or context.get("caller") or "chatgpt").strip()
    payload = dict(parameters.get("payload") or {})
    if parameters.get("worktree_required") is not None:
        payload["worktree_required"] = parameters.get("worktree_required")
    if parameters.get("repo_optional") is not None:
        payload["repo_optional"] = parameters.get("repo_optional")
    out = icl.create_ops_task(
        assignee=assignee,
        title=title,
        objective=parameters.get("objective"),
        checklist=parameters.get("checklist"),
        evidence_required=parameters.get("evidence_required"),
        priority=str(parameters.get("priority") or "normal"),
        from_agent=from_agent,
        correlation_id=parameters.get("correlation_id"),
        project_id=parameters.get("project_id"),
        related_project=parameters.get("related_project"),
        repo=parameters.get("repo"),
        base_ref=parameters.get("base_ref"),
        work_branch=parameters.get("work_branch"),
        task_class=parameters.get("task_class"),
        execution_lane=parameters.get("execution_lane"),
        preferred_provider=parameters.get("preferred_provider"),
        preferred_model=parameters.get("preferred_model"),
        idempotency_key=idem,
        conversation_ref=parameters.get("conversation_ref"),
        source_message_id=parameters.get("source_message_id"),
        execution_node=parameters.get("execution_node"),
        payload=payload or None,
    )
    from inneros_core_runtime import ops_coordination_evidence_routing as ocer

    normalized = ocer.normalize_create_ops_task_tool_result(out)
    body = {
        "ok": bool(normalized.get("ok")),
        "capability": "coordination.ops.create_task.v1",
        "create_ops_task": normalized,
        "task_id": normalized.get("task_id"),
        "execution_node": normalized.get("execution_node"),
        "execution_node_reason": normalized.get("execution_node_reason"),
        "owner_execution_summary": normalized.get("owner_execution_summary"),
    }
    if normalized.get("error"):
        body["error"] = normalized["error"]
    return body


RECOVER_TASK_MANIFEST: dict[str, Any] = {
    "capability_id": "coordination.ops.recover_task.v1",
    "version": "1.0.0",
    "title": "Targeted Single-Task OPS Recovery (Preflight, Dry-Run, Lock & Audit)",
    "domain": "coordination",
    "risk_class": "high",
    "mode": "gated_mutation",
    "description": (
        "Recover ONE orphaned/dead-workflow OPS task via canonical transition with expected_revision "
        "optimistic locking, Temporal running-state guard, preflight checks, dry_run simulation (default true), "
        "idempotency_key replay protection, per-task lock, and audit trail. Never performs global resets."
    ),
    "keywords": [
        "ops",
        "recover",
        "recovery",
        "orphan",
        "worker_starting",
        "hydrating",
        "coordination",
        "temporal",
        "preflight",
        "dry_run",
        "idempotency",
        "revision",
    ],
    "parameters_schema": {
        "type": "object",
        "properties": {
            "task_id": {
                "type": "string",
                "description": "Single concrete ops_<id> task identifier to recover.",
            },
            "expected_revision": {
                "type": "integer",
                "minimum": 1,
                "description": "Expected current Mongo revision for optimistic concurrency.",
            },
            "dry_run": {
                "type": "boolean",
                "default": True,
                "description": "When true (default), run preflight and return planned transition without mutating.",
            },
            "idempotency_key": {
                "type": "string",
                "description": "Idempotency key (required when dry_run=false).",
            },
            "repo_override": {
                "type": "string",
                "description": "Optional allowlisted owner/repo to replace an invalid inferred repo slug.",
            },
            "clear_invalid_repo": {
                "type": "boolean",
                "default": False,
                "description": "Clear an invalid false-slug repo when no repo_override is supplied.",
            },
            "re_dispatch": {
                "type": "boolean",
                "default": True,
                "description": "Start a fresh canonical Temporal workflow run after recovering Mongo state.",
            },
            "reason": {
                "type": "string",
                "description": "Human-readable audit reason for recovery.",
            },
        },
        "required": ["task_id", "expected_revision"],
        "additionalProperties": False,
    },
    "required_scopes": ["ralfia:write"],
}


def coordination_ops_recover_task_handler(
    parameters: dict[str, Any],
    context: dict[str, Any],
) -> dict[str, Any]:
    from inneros_core_runtime import ops_task_recovery as otr

    actor = str(context.get("actor") or context.get("caller") or "chatgpt").strip()
    dry_run = parameters.get("dry_run")
    if dry_run is None:
        dry_run = True
    return otr.recover_single_ops_task(
        task_id=str(parameters.get("task_id") or "").strip(),
        expected_revision=parameters.get("expected_revision"),
        actor=actor,
        dry_run=bool(dry_run),
        idempotency_key=str(parameters.get("idempotency_key") or "").strip(),
        repo_override=parameters.get("repo_override"),
        clear_invalid_repo=bool(parameters.get("clear_invalid_repo", False)),
        re_dispatch=bool(parameters.get("re_dispatch", True)),
        reason=str(parameters.get("reason") or "").strip(),
    )


def register_coordination_ops_capabilities() -> int:
    register_capability(MANIFEST, coordination_ops_create_task_handler)
    register_capability(RECOVER_TASK_MANIFEST, coordination_ops_recover_task_handler)
    return 2