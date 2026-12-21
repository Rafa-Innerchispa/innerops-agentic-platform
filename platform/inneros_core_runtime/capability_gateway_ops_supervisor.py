"""OPS supervisor review/resume capabilities (compact gateway, not MCP tool surface)."""

from __future__ import annotations

from typing import Any, Callable

from inneros_core_runtime.capability_gateway import register_capability
from inneros_core_runtime import ops_intel_supervisor as ois
from inneros_core_runtime import ide_agent_fabric as iaf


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
) -> dict[str, Any]:
    return {
        "capability_id": capability_id,
        "version": "1.0.0",
        "title": title,
        "domain": "coordination",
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


def register_ops_supervisor_capabilities() -> int:
    specs: list[tuple[dict[str, Any], Callable[..., dict[str, Any]]]] = [
        (
            _manifest(
                "ops.supervisor.memory.get.v1",
                title="Intel supervisor memory (read)",
                description="Versioned OPS/project supervisor memory for agent/model recovery.",
                keywords=["supervisor", "memory", "resume", "intel", "ops_submit_review_verdict"],
                mode="read_only",
                risk_class="low",
                properties={
                    "project_id": {"type": "string"},
                    "task_id": {"type": "string"},
                    "attempt_id": {"type": "string"},
                },
                required=["task_id"],
            ),
            ois.get_supervisor_memory,
        ),
        (
            _manifest(
                "ops.supervisor.memory.upsert.v1",
                title="Intel supervisor memory (incremental)",
                description="CAS upsert checkpoint SHA, tests, pending, decisions — no secrets.",
                keywords=["supervisor", "memory", "checkpoint", "dossier"],
                mode="mutation",
                risk_class="medium",
                properties={
                    "project_id": {"type": "string"},
                    "task_id": {"type": "string"},
                    "attempt_id": {"type": "string"},
                    "expected_memory_revision": {"type": "integer"},
                    "incremental_summary": {"type": "string"},
                    "pending": {"type": "array", "items": {"type": "string"}},
                    "checkpoint_sha": {"type": "string"},
                    "worktree": {"type": "string"},
                    "tests": {"type": "object"},
                    "decision": {"type": "object"},
                    "event": {"type": "object"},
                    "source_refs": {"type": "array"},
                    "actor": {"type": "string"},
                },
                required=["project_id", "task_id"],
                required_scopes=["ralfia:write"],
            ),
            ois.upsert_supervisor_memory,
        ),
        (
            _manifest(
                "ops.review.run_independent.v1",
                title="Run independent review (AG-61 + AG-62 advisory)",
                description="ops_run_independent_review — deterministic + rubric; never auto-completes.",
                keywords=["ops_run_independent_review", "AG-61", "AG-62", "review", "audit"],
                mode="read_only",
                risk_class="low",
                properties={
                    "task_id": {"type": "string"},
                    "evidence": {"type": "object"},
                    "rubric_notes": {"type": "string"},
                },
                required=["task_id"],
            ),
            lambda **kwargs: _run_independent(**kwargs),
        ),
        (
            _manifest(
                "ops.review.submit_verdict.v1",
                title="Submit advisory review verdict",
                description="ops_submit_review_verdict — records verdict in supervisor memory; human close required.",
                keywords=["ops_submit_review_verdict", "verdict", "review", "advisory"],
                mode="mutation",
                risk_class="medium",
                properties={
                    "task_id": {"type": "string"},
                    "verdict": {"type": "string"},
                    "summary": {"type": "string"},
                    "actor": {"type": "string"},
                    "agent_role": {"type": "string"},
                    "model": {"type": "string"},
                    "cost_usd": {"type": "number"},
                    "rubric": {"type": "object"},
                    "evidence": {"type": "object"},
                    "project_id": {"type": "string"},
                    "attempt_id": {"type": "string"},
                },
                required=["task_id", "verdict", "summary"],
                required_scopes=["ralfia:write"],
            ),
            ois.submit_review_verdict,
        ),
        (
            _manifest(
                "ops.review.reopen.v1",
                title="Reopen impugned certification (REVIEW_REOPENED)",
                description="Owner-authorized CAS reopen completed → verification; immutable history.",
                keywords=["reopen", "REVIEW_REOPENED", "impugn", "certification"],
                mode="gated_mutation",
                risk_class="high",
                properties={
                    "task_id": {"type": "string"},
                    "reason": {"type": "string"},
                    "owner_authorized": {"type": "boolean"},
                    "expected_revision": {"type": "integer"},
                    "actor": {"type": "string"},
                    "idempotency_key": {"type": "string"},
                    "max_reopen_attempts": {"type": "integer"},
                    "respawn_temporal": {"type": "boolean"},
                },
                required=["task_id", "reason", "owner_authorized", "expected_revision"],
                required_scopes=["ralfia:write"],
            ),
            ois.reopen_certification_review,
        ),
    ]

    for manifest, fn in specs:
        register_capability(manifest, _handler(fn))
    return len(specs)


def _run_independent(
    *,
    task_id: str,
    evidence: dict[str, Any] | None = None,
    rubric_notes: str = "",
) -> dict[str, Any]:
    from raphiia_openai import mongo_store
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL

    task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": task_id.strip()}, {"_id": 0})
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": task_id}
    ag61 = ois.ag61_deterministic_audit(task, evidence)
    ag62 = ois.ag62_independent_review_advisory(task, evidence=evidence, rubric_notes=rubric_notes)
    return {
        "ok": True,
        "task_id": task_id,
        "AG-61": ag61,
        "AG-62": ag62,
        "resume_hint": iaf.CAPABILITY_RESUME,
    }