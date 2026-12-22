"""Relanzar órdenes OPS terminales (failed/cancelled/blocked) sin duplicar trabajo ciego."""

from __future__ import annotations

import re
from typing import Any

from raphiia_openai import mongo_store

from inneros_core_runtime.coordination_live import OPS_TASKS_COL, create_ops_task

RETRYABLE_STATUSES = frozenset(
    {"failed", "cancelled", "canceled", "blocked", "partial", "changes_required"}
)


def _retry_count(task: dict[str, Any]) -> int:
    attempts = task.get("human_task_attempts")
    if isinstance(attempts, list) and attempts:
        return len(attempts)
    return int(task.get("retry_generation") or 0) + 1


def ops_task_failure_digest(task_id: str) -> dict[str, Any]:
    """Read-only: por qué terminó y qué evidencia quedó."""
    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": tid}
    status = str(task.get("status") or "").lower()
    evidence = task.get("candidate_evidence") if isinstance(task.get("candidate_evidence"), dict) else {}
    if not evidence and isinstance(task.get("evidence"), dict):
        evidence = task.get("evidence") or {}
    notes = str(evidence.get("notes") or task.get("completion_notes") or "")[:4000]
    return {
        "ok": True,
        "task_id": tid,
        "status": status,
        "title": task.get("title"),
        "correlation_id": task.get("correlation_id"),
        "human_task_id": task.get("human_task_id"),
        "assignee": task.get("assignee"),
        "preferred_provider": task.get("preferred_provider"),
        "preferred_model": task.get("preferred_model"),
        "execution_node": task.get("execution_node") or task.get("owner_execution_node"),
        "admission_normalized": task.get("admission_normalized"),
        "claim_error": task.get("claim_error"),
        "cancel_reason": task.get("cancel_reason"),
        "work_branch": task.get("work_branch"),
        "repo": task.get("repo"),
        "commit_sha": evidence.get("commit_sha"),
        "verify_skip_reason": evidence.get("verify_skip_reason"),
        "test_results": evidence.get("test_results"),
        "notes_excerpt": notes[:1200] if notes else None,
        "retryable": status in RETRYABLE_STATUSES and not task.get("superseded_by"),
        "superseded_by": task.get("superseded_by"),
        "supersedes_task_id": task.get("supersedes_task_id"),
        "updated_at": task.get("updated_at"),
    }


def retry_ops_task(
    task_id: str,
    *,
    owner_actor: str = "RAFAEL",
    reason: str = "owner_retry",
    from_agent: str = "owner",
) -> dict[str, Any]:
    """Crea una OPS **nueva** con `supersedes_task_id` (último recurso).

    Si la tarea está en `changes_required` con `review_recoverable`, usar
    `ops_durable_review_loop.authorize_review_retry` o approve owner para reanudar
    la misma `task_id` vía Temporal (sin duplicar).
    """
    tid = (task_id or "").strip()
    prior = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not prior:
        return {"ok": False, "error": "task_not_found", "task_id": tid}
    status = str(prior.get("status") or "").lower()
    if prior.get("superseded_by"):
        return {
            "ok": False,
            "error": "already_superseded",
            "task_id": tid,
            "superseded_by": prior.get("superseded_by"),
        }
    if status not in RETRYABLE_STATUSES:
        return {"ok": False, "error": "not_retryable", "task_id": tid, "status": status}

    gen = _retry_count(prior) + 1
    idem = f"{tid}-retry-{gen}"
    payload = dict(prior.get("payload") or {})
    payload["retry_of_task_id"] = tid
    payload["retry_generation"] = gen
    payload["retry_reason"] = str(reason or "owner_retry")[:240]
    payload["owner_approved"] = False
    payload.pop("execution_profile", None)
    payload.pop("bounded_verify_policy", None)
    payload["admission_profile_override"] = "coding"

    digest = ops_task_failure_digest(tid)
    retry_objective = (prior.get("objective") or prior.get("title") or "").strip()
    retry_objective += (
        f"\n\n[retry gen={gen} of {tid} reason={reason}] "
        f"Prior status={status}. "
        f"Admission was {digest.get('admission_normalized') or 'n/a'}. "
        f"Commit={digest.get('commit_sha') or 'none'}. "
        "Re-ejecutar verificación/cierre; no duplicar merges a main."
    )

    out = create_ops_task(
        str(prior.get("assignee") or prior.get("preferred_provider") or "cursor"),
        str(prior.get("title") or "Retry OPS"),
        objective=retry_objective[:12000],
        from_agent=from_agent,
        priority=str(prior.get("priority") or "high"),
        correlation_id=str(prior.get("correlation_id") or prior.get("human_task_id") or tid),
        repo=prior.get("repo"),
        base_ref=prior.get("base_ref"),
        work_branch=None,
        task_class=str(prior.get("task_class") or "coding"),
        execution_lane=prior.get("execution_lane"),
        preferred_provider=prior.get("preferred_provider"),
        preferred_model=prior.get("preferred_model"),
        execution_node=prior.get("execution_node") or prior.get("owner_execution_node"),
        source_message_id=prior.get("source_message_id"),
        parent_task_id=prior.get("parent_task_id") or tid,
        supersedes_task_id=tid,
        idempotency_key=idem,
        payload=payload,
        human_task_id=prior.get("human_task_id"),
    )
    if not out.get("ok"):
        return {"ok": False, "error": "create_failed", "prior_task_id": tid, "create": out}

    new_tid = str(out.get("task_id") or "")
    db = mongo_store.get_db()
    db[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {
                "superseded_by": new_tid,
                "superseded_at": out.get("task", {}).get("created_at"),
                "updated_at": out.get("task", {}).get("created_at"),
            },
            "$inc": {"revision": 1},
        },
    )
    return {
        "ok": True,
        "prior_task_id": tid,
        "prior_status": status,
        "task_id": new_tid,
        "retry_generation": gen,
        "digest": digest,
        "create": out,
        "owner_pocket_line": (out.get("owner_pocket_line") or new_tid),
        "owner_say_to_user_es": (
            f"Reintento registrado: nueva OPS {new_tid} sustituye a {tid} (gen {gen}). "
            "Autoriza en el móvil como siempre."
        ),
    }