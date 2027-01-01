"""Durable review → changes_required → retry_authorized → resume (same task_id).

Temporal owns workflow lifecycle; Mongo holds authoritative task projections; NATS
events fan out transitions. Never auto-approve PASS; never retry non-idempotent effects
without an explicit owner grant and bounded attempt counter.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from datetime import datetime, timezone
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from raphiia_openai import mongo_store, ralfia_time

REVIEW_COL = "ops_durable_review_events"
DEFAULT_MAX_ATTEMPTS = max(1, int(os.getenv("INNEROS_REVIEW_MAX_ATTEMPTS", "3")))
BACKOFF_BASE_SEC = max(30, int(os.getenv("INNEROS_REVIEW_BACKOFF_BASE_SEC", "120")))

RECOVERABLE_REVIEW_STATUSES = frozenset({"verification", "changes_required", "review_changes_required"})


def _now() -> str:
    return ralfia_time.now_utc_iso()


def _event_id(task_id: str, idempotency_key: str) -> str:
    digest = hashlib.sha256(f"{task_id}|{idempotency_key}".encode()).hexdigest()[:16]
    return f"rev_{digest}"


def _backoff_seconds(attempt: int) -> int:
    return min(3600, BACKOFF_BASE_SEC * (2 ** max(0, attempt - 1)))


def preflight_before_mutation(task_id: str, *, actor: str) -> dict[str, Any]:
    """Inspect live task + leases before any review-loop write."""
    from inneros_core_runtime import ops_task_recovery as otr

    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    workflow_id = str(task.get("workflow_id") or f"ops_task:{task_id}")
    return {
        "ok": bool(task),
        "task_id": task_id,
        "actor": actor,
        "revision": task.get("revision"),
        "status": task.get("status"),
        "active_lease": otr._active_lease_info(db, task_id),  # noqa: SLF001
        "temporal": otr._inspect_temporal_workflow(workflow_id),  # noqa: SLF001
    }


def record_supervisor_review(
    task_id: str,
    *,
    evidence: dict[str, Any] | None = None,
    task_class: str | None = None,
    actor: str = "supervisor_intel",
    idempotency_key: str,
    use_langgraph: bool = True,
) -> dict[str, Any]:
    """Semantic supervisor verdict; never promotes to completed without authorized PASS."""
    tid = (task_id or "").strip()
    ikey = (idempotency_key or "").strip()
    if not tid or not ikey:
        return {"ok": False, "error": "task_id_and_idempotency_key_required"}

    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": tid}

    status = str(task.get("status") or "").lower()
    if status not in RECOVERABLE_REVIEW_STATUSES and status != "completed":
        return {"ok": False, "error": "invalid_status_for_review", "status": status}

    eid = _event_id(tid, ikey)
    if db[REVIEW_COL].find_one({"event_id": eid}, {"_id": 1}):
        row = db[REVIEW_COL].find_one({"event_id": eid}, {"_id": 0})
        return {"ok": True, "duplicate": True, "event_id": eid, "record": row}

    merged_evidence = {**(task.get("candidate_evidence") or {}), **(evidence or {})}
    tclass = (task_class or task.get("task_class") or "coding").strip().lower()

    if use_langgraph:
        from inneros_core_runtime.langgraph_supervisor_reasoning import run_semantic_supervisor_review

        review = run_semantic_supervisor_review(
            task_id=tid,
            task_class=tclass,
            evidence=merged_evidence,
        )
    else:
        from inneros_core_runtime import ops_task_evals as ote

        review = ote.deterministic_supervisor_review(tid, tclass, merged_evidence)

    verdict = str(review.get("verdict") or "CHANGES_REQUIRED").upper()
    if verdict == "PASS":
        return {
            "ok": True,
            "task_id": tid,
            "verdict": verdict,
            "review": review,
            "note": "PASS_requires_separate_finalize_verification_with_owner_grant",
            "event_id": eid,
        }

    attempt = int(task.get("review_attempt") or 0) + 1
    if attempt > DEFAULT_MAX_ATTEMPTS:
        return escalate_review_exhausted(tid, review=review, actor=actor)

    now = _now()
    doc = {
        "event_id": eid,
        "task_id": tid,
        "idempotency_key": ikey,
        "kind": "supervisor_review",
        "verdict": "CHANGES_REQUIRED",
        "review": review,
        "attempt": attempt,
        "created_at": now,
        "actor": actor,
    }
    db[REVIEW_COL].insert_one(doc)

    filt: dict[str, Any] = {"task_id": tid}
    if task.get("revision") is not None:
        filt["revision"] = task["revision"]

    payload = dict(task.get("payload") or {})
    payload["review_cycle_active"] = True
    patch = {
        "status": "changes_required",
        "review_recoverable": True,
        "review_attempt": attempt,
        "review_last_verdict": verdict,
        "review_reasons": review.get("reasons"),
        "review_model_effective": review.get("model_effective"),
        "review_provider_effective": review.get("provider_effective"),
        "review_cost_usd": review.get("inference_cost_usd", 0.0),
        "review_backoff_until": _iso_after(_backoff_seconds(attempt)),
        "review_verdict": verdict,
        "updated_at": now,
        "updated_by": actor,
        "payload": payload,
    }
    change = db[OPS_TASKS_COL].update_one(filt, {"$set": patch, "$inc": {"revision": 1}})
    if getattr(change, "modified_count", 0) != 1:
        return {"ok": False, "error": "concurrent_review_race", "task_id": tid}

    from inneros_core_runtime import durable_coordination_spine as spine

    spine.publish_event(
        "ops.review.changes_required",
        actor=actor,
        task_id=tid,
        status="changes_required",
        payload={"attempt": attempt, "review": review},
    )
    if task.get("owner_authorized_at"):
        try:
            from inneros_core_runtime.ops_remediation_schedule import schedule_ops_remediation

            schedule_ops_remediation(
                tid,
                "review_changes_required",
                delay_seconds=8,
                source="ops_durable_review_loop",
            )
        except Exception:
            pass
    return {"ok": True, "task_id": tid, "status": "changes_required", "review": review, "event_id": eid}


def _iso_after(seconds: int) -> str:
    dt = datetime.now(timezone.utc).timestamp() + seconds
    return datetime.fromtimestamp(dt, tz=timezone.utc).isoformat()


def authorize_review_retry(
    task_id: str,
    *,
    owner_actor: str,
    decision_id: str | None = None,
    idempotency_key: str,
    scope: str = "review_retry",
) -> dict[str, Any]:
    """Owner grant (ntfy/Alexa/WhatsApp registry) to resume same task_id."""
    tid = (task_id or "").strip()
    ikey = (idempotency_key or "").strip()
    if not tid or not ikey:
        return {"ok": False, "error": "task_id_and_idempotency_key_required"}

    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
    if not task:
        return {"ok": False, "error": "task_not_found"}

    status = str(task.get("status") or "").lower()
    if status != "changes_required":
        return {"ok": False, "error": "not_in_changes_required", "status": status}

    from inneros_core_runtime import ops_owner_decision_registry as oodr

    if decision_id:
        consumed = oodr.consume_decision(
            task_id=tid,
            nonce=decision_id,
            decision="approve",
            channel=scope,
            owner_actor=owner_actor,
        )
        if not consumed.get("ok"):
            return consumed
    elif not task.get("owner_authorized_at"):
        return {"ok": False, "error": "owner_authorization_missing"}

    eid = _event_id(tid, f"retry_auth:{ikey}")
    if db[REVIEW_COL].find_one({"event_id": eid}, {"_id": 1}):
        return {"ok": True, "duplicate": True, "event_id": eid}

    now = _now()
    db[REVIEW_COL].insert_one(
        {
            "event_id": eid,
            "task_id": tid,
            "kind": "retry_authorized",
            "owner_actor": owner_actor,
            "created_at": now,
            "idempotency_key": ikey,
        }
    )

    filt: dict[str, Any] = {"task_id": tid, "status": "changes_required"}
    if task.get("revision") is not None:
        filt["revision"] = task["revision"]

    token = secrets.token_hex(16)
    patch = {
        "status": "in_progress",
        "review_retry_authorized_at": now,
        "review_retry_authorized_by": owner_actor,
        "review_resume_token": token,
        "updated_at": now,
        "updated_by": owner_actor,
        "last_heartbeat_at": now,
    }
    update: dict[str, Any] = {"$set": patch, "$inc": {"revision": 1}}
    from inneros_core_runtime.ops_headless_execution_policy import PHONE_APPROVAL_CHANNELS

    if decision_id and str(scope or "").strip().lower() in PHONE_APPROVAL_CHANNELS:
        # A consumed owner decision buys exactly one more run of the same task.
        # Clear the finished run's markers or nothing would ever pick it up.
        patch["owner_retry_grant_at"] = now
        patch["do_not_auto_dispatch"] = False
        patch["payload.do_not_auto_dispatch"] = False
        patch["headless_dispatch_attempts"] = 0
        update["$unset"] = {
            key: ""
            for key in (
                "headless_execution_started_at",
                "headless_execution_finished_at",
                "headless_execution_pid",
                "headless_execution_unit",
                "provider_execution_started_at",
                "provider_execution_finished_at",
                "headless_last_result",
                "resource_guard",
                "claim_error",
            )
        }
    change = db[OPS_TASKS_COL].update_one(filt, update)
    if getattr(change, "modified_count", 0) != 1:
        return {"ok": False, "error": "concurrent_retry_authorization_race"}

    from inneros_core_runtime import durable_coordination_spine as spine

    temporal = spine.signal_task_workflow(
        tid,
        "review_retry_authorized",
        {"task_id": tid, "resume_token": token, "attempt": task.get("review_attempt")},
    )
    return {
        "ok": True,
        "task_id": tid,
        "status": "in_progress",
        "resume_token": token,
        "temporal": temporal,
        "event_id": eid,
    }


def escalate_review_exhausted(task_id: str, *, review: dict[str, Any], actor: str) -> dict[str, Any]:
    db = mongo_store.get_db()
    now = _now()
    db[OPS_TASKS_COL].update_one(
        {"task_id": task_id},
        {
            "$set": {
                "status": "pending_human_review",
                "review_escalated_at": now,
                "review_escalation_reason": "max_review_attempts",
                "updated_at": now,
                "updated_by": actor,
            },
            "$inc": {"revision": 1},
        },
    )
    return {
        "ok": False,
        "error": "review_attempts_exhausted",
        "task_id": task_id,
        "max_attempts": DEFAULT_MAX_ATTEMPTS,
        "review": review,
    }


def reconcile_completed_vs_review_required(
    task_id: str,
    *,
    preserve_commit_sha: str | None = None,
    dry_run: bool = True,
    actor: str = "reconcile",
) -> dict[str, Any]:
    """Fix Mongo contradiction: status=completed but review CHANGES_REQUIRED / receipt mismatch."""
    tid = (task_id or "").strip()
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
    if not task:
        return {"ok": False, "error": "task_not_found"}

    status = str(task.get("status") or "").lower()
    last_verdict = str(task.get("review_last_verdict") or task.get("human_review_verdict") or "").upper()
    receipt = task.get("verified_receipt") if isinstance(task.get("verified_receipt"), dict) else {}
    files_receipt = int(receipt.get("files_count") or 0)
    obj = int(task.get("objective_files_count") or (task.get("candidate_evidence") or {}).get("objective_files_count") or 0)
    contradiction = (
        status == "completed"
        and (
            last_verdict == "CHANGES_REQUIRED"
            or (obj > 0 and files_receipt == 0)
        )
    )
    proposal = {
        "task_id": tid,
        "contradiction": contradiction,
        "status": status,
        "last_verdict": last_verdict,
        "files_receipt": files_receipt,
        "objective_files": obj,
        "preserve_commit_sha": preserve_commit_sha or task.get("preserve_commit_sha"),
    }
    if not contradiction:
        return {"ok": True, "contradiction": False, "proposal": proposal}

    target_patch = {
        "status": "changes_required",
        "review_recoverable": True,
        "completion_certification": None,
        "verified_receipt": None,
        "reconcile_note": "completed_vs_review_contradiction",
        "updated_at": _now(),
        "updated_by": actor,
    }
    if preserve_commit_sha:
        target_patch["preserve_commit_sha"] = preserve_commit_sha
        ce = dict(task.get("candidate_evidence") or {})
        ce["commit_sha"] = preserve_commit_sha
        target_patch["candidate_evidence"] = ce

    proposal["target_patch"] = target_patch
    if dry_run:
        return {"ok": True, "dry_run": True, "proposal": proposal}

    filt: dict[str, Any] = {"task_id": tid, "revision": task.get("revision")}
    change = db[OPS_TASKS_COL].update_one(filt, {"$set": target_patch, "$inc": {"revision": 1}})
    if getattr(change, "modified_count", 0) != 1:
        return {"ok": False, "error": "concurrent_reconcile_race", "proposal": proposal}
    return {"ok": True, "dry_run": False, "applied": True, "proposal": proposal}


def reconcile_false_pass_reopen(
    task_id: str,
    *,
    preserve_commit_sha: str,
    dry_run: bool = True,
    actor: str = "reconcile",
) -> dict[str, Any]:
    """FE48-style impugned PASS: keep work SHA, reopen for authorized human review."""
    tid = (task_id or "").strip()
    if len((preserve_commit_sha or "").strip()) < 7:
        return {"ok": False, "error": "preserve_commit_sha_required"}
    out = reconcile_completed_vs_review_required(
        tid,
        preserve_commit_sha=preserve_commit_sha,
        dry_run=dry_run,
        actor=actor,
    )
    if out.get("ok") and out.get("proposal", {}).get("contradiction"):
        patch_extra = {
            "human_review_verdict": "IMPUGNED_PASS",
            "review_reopen_authorized": dry_run is False,
            "review_last_verdict": "CHANGES_REQUIRED",
        }
        out["proposal"]["target_patch"] = {**out["proposal"].get("target_patch", {}), **patch_extra}
        if not dry_run:
            db = mongo_store.get_db()
            db[OPS_TASKS_COL].update_one({"task_id": tid}, {"$set": patch_extra})
    return out


def owner_approve_resume_same_task(
    task_id: str,
    *,
    owner_actor: str,
    nonce: str,
    channel: str,
) -> dict[str, Any]:
    """Owner ACK on ntfy/Telegram/Alexa/push: resume **same** task_id when in changes_required."""
    tid = (task_id or "").strip()
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    status = str(task.get("status") or "").lower()
    if status == "changes_required" and task.get("review_recoverable"):
        return authorize_review_retry(
            tid,
            owner_actor=owner_actor,
            decision_id=nonce,
            idempotency_key=f"owner-{channel}-{nonce}",
            scope=channel,
        )
    return {
        "ok": False,
        "routed": False,
        "task_id": tid,
        "status": status,
        "reason": "not_changes_required_recoverable",
    }


def windows_reviewer_client_route(task_id: str, *, host_id: str | None = None) -> dict[str, Any]:
    """Windows reviewer is a client of the canonical Intel supervisor, not a second authority."""
    from inneros_core_runtime import capability_gateway_windows as cgw

    health = cgw.windows_bridge_health(host_id=host_id)
    return {
        "ok": True,
        "task_id": task_id,
        "supervisor_authority": "ralphi-ia-ver-10",
        "windows_role": "review_client_only",
        "windows_bridge": health,
        "notify_channels": ["ntfy", "alexa_atlas_control"],
    }