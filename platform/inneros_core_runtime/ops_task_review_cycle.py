"""Persistent review cycle: same task_id, preserved commits, reviewer gate before COMPLETED."""

from __future__ import annotations

import uuid
from typing import Any

from raphiia_openai import mongo_store, ralfia_time

from inneros_core_runtime.coordination_live import OPS_TASKS_COL

VERDICT_PASS = "PASS"
VERDICT_CHANGES_REQUIRED = "CHANGES_REQUIRED"
VERDICT_BLOCKED = "BLOCKED"

_REVIEWABLE = frozenset({"verification", "failed", "changes_required", "pending_human_review", "partial"})
MAX_REVIEW_ATTEMPTS = 3


def _changes_attempt_count(task: dict[str, Any]) -> int:
    n = 0
    try:
        n = int(task.get("review_attempt") or 0)
    except (TypeError, ValueError):
        n = 0
    journal = task.get("review_journal") if isinstance(task.get("review_journal"), list) else []
    journal_n = sum(
        1
        for row in journal
        if isinstance(row, dict) and str(row.get("verdict") or "").upper() == VERDICT_CHANGES_REQUIRED
    )
    return max(n, journal_n)


def _attempt_id() -> str:
    return f"att_{uuid.uuid4().hex[:12]}"


def _baseline_evidence(task: dict[str, Any]) -> dict[str, Any]:
    cand = task.get("candidate_evidence") if isinstance(task.get("candidate_evidence"), dict) else {}
    agent = task.get("candidate_agent_result") if isinstance(task.get("candidate_agent_result"), dict) else {}
    hr = task.get("headless_evidence_receipt") if isinstance(task.get("headless_evidence_receipt"), dict) else {}
    return {**agent, **cand, **hr}


def submit_review_verdict(
    task_id: str,
    *,
    verdict: str,
    reviewer_id: str = "chatgpt",
    findings: str = "",
    checklist_pending: list[str] | None = None,
    evidence_refs: list[str] | None = None,
) -> dict[str, Any]:
    """Reviewer (ChatGPT) marks work not done → same OPS, no new task_id."""
    tid = (task_id or "").strip()
    v = (verdict or "").strip().upper()
    if v not in {VERDICT_PASS, VERDICT_CHANGES_REQUIRED, VERDICT_BLOCKED}:
        return {"ok": False, "error": "invalid_verdict", "allowed": [VERDICT_PASS, VERDICT_CHANGES_REQUIRED, VERDICT_BLOCKED]}

    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": tid}

    status = str(task.get("status") or "").lower()
    if v == VERDICT_PASS and status not in {"verification", "changes_required", "failed", "partial"}:
        return {"ok": False, "error": "pass_only_from_review_states", "status": status}

    if v == VERDICT_CHANGES_REQUIRED and _changes_attempt_count(task) >= MAX_REVIEW_ATTEMPTS:
        v = VERDICT_BLOCKED
        findings = (
            f"review_attempts_exhausted:{MAX_REVIEW_ATTEMPTS}; " + (findings or "")
        )[:8000]

    now = ralfia_time.now_utc_iso()
    baseline = _baseline_evidence(task)
    sha = str(baseline.get("commit_sha") or "").strip()
    entry = {
        "at": now,
        "attempt_id": _attempt_id(),
        "reviewer_id": reviewer_id,
        "verdict": v,
        "findings": (findings or "")[:8000],
        "checklist_pending": list(checklist_pending or [])[:40],
        "evidence_refs": list(evidence_refs or [])[:20],
        "preserved_commit_sha": sha or None,
        "prior_status": status,
    }

    if v == VERDICT_PASS:
        from inneros_core_runtime import ops_lifecycle as ol

        patch: dict[str, Any] = {
            "review_verdict": VERDICT_PASS,
            "reviewed_at": now,
            "reviewer_id": reviewer_id,
            "updated_at": now,
        }
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {
                "$set": patch,
                "$push": {"review_journal": {"$each": [entry], "$slice": -30}},
                "$inc": {"revision": 1},
            },
        )
        if status == "verification":
            fin = ol.finalize_verification_to_completed(tid, actor=reviewer_id, evidence=baseline)
            return {"ok": bool(fin.get("ok")), "task_id": tid, "verdict": v, "finalize": fin, "journal_entry": entry}
        return {"ok": True, "task_id": tid, "verdict": v, "note": "pass_recorded_non_verification_status", "status": status}

    target_status = "blocked" if v == VERDICT_BLOCKED else "changes_required"
    payload = dict(task.get("payload") or {})
    payload["review_cycle_active"] = True
    payload["preserved_baseline_commit_sha"] = sha or payload.get("preserved_baseline_commit_sha")
    if checklist_pending:
        payload["review_checklist_pending"] = checklist_pending[:40]

    db[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {
                "status": target_status,
                "review_verdict": v,
                "reviewer_id": reviewer_id,
                "reviewed_at": now,
                "review_findings": (findings or "")[:8000],
                "review_attempt": _changes_attempt_count(task) + 1,
                "payload": payload,
                "updated_at": now,
                "completion_certification": None,
                "owner_outcome_class": "review_changes_required" if v == VERDICT_CHANGES_REQUIRED else "review_blocked",
            },
            "$push": {"review_journal": {"$each": [entry], "$slice": -30}},
            "$inc": {"revision": 1},
        },
    )
    _notify_review_phase(task, verdict=v, entry=entry)
    context_refresh: dict[str, Any] | None = None
    if v == VERDICT_CHANGES_REQUIRED:
        try:
            from inneros_core_runtime import agent_context_bootstrap as acb

            refreshed = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or task
            context_refresh = acb.refresh_ops_task_context(
                refreshed,
                reason="review_changes_required",
            )
        except Exception:
            context_refresh = {"ok": False, "skipped": "context_refresh_failed"}
    if v == VERDICT_CHANGES_REQUIRED and task.get("owner_authorized_at"):
        try:
            from inneros_core_runtime.ops_remediation_schedule import schedule_ops_remediation

            schedule_ops_remediation(
                tid,
                "review_changes_required",
                delay_seconds=8,
                source="ops_task_review_cycle",
            )
        except Exception:
            pass
    return {
        "ok": True,
        "task_id": tid,
        "status": target_status,
        "verdict": v,
        "preserved_commit_sha": sha,
        "journal_entry": entry,
        "owner_say_to_user_es": (
            f"Revisión {v} en la misma OPS {tid}. Commit conservado: {sha or 'sin SHA'}. "
            "Autoriza reintento técnico cuando quieras continuar (sin nueva ops_)."
        ),
        "context_refresh": context_refresh,
    }


def authorize_review_continue(
    task_id: str,
    *,
    actor: str = "RAFAEL",
    scope: str = "remediation_only",
    spawn_headless: bool = True,
) -> dict[str, Any]:
    """Owner approves continuing same task_id — clears zombie lease, respawns executor."""
    tid = (task_id or "").strip()
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "task_not_found"}

    status = str(task.get("status") or "").lower()
    allowed = {"changes_required", "failed", "verification", "blocked", "partial", "claimed", "awaiting_cursor_claim"}
    in_progress_retry = False
    if status == "in_progress":
        from inneros_core_runtime import ops_headless_zombie_reconciler as ohz

        pid = int(task.get("headless_execution_pid") or 0)
        in_progress_retry = (
            str(task.get("review_verdict") or "") == "RETRY_AUTHORIZED"
            or bool((task.get("payload") or {}).get("review_cycle_active"))
            or (pid > 0 and not ohz._pid_alive(pid))
        )
    if status not in allowed and not in_progress_retry:
        return {"ok": False, "error": "not_authorized_for_continue", "status": status}

    now = ralfia_time.now_utc_iso()
    gen = int(task.get("review_retry_generation") or 0) + 1
    if gen > MAX_REVIEW_ATTEMPTS:
        return {
            "ok": False,
            "error": "review_attempts_exhausted",
            "task_id": tid,
            "generation": gen - 1,
            "max_attempts": MAX_REVIEW_ATTEMPTS,
        }
    payload = dict(task.get("payload") or {})
    payload["review_retry_authorized_at"] = now
    payload["review_retry_authorized_by"] = actor
    payload["review_retry_scope"] = (scope or "remediation_only")[:240]
    payload["review_cycle_active"] = True
    payload["do_not_auto_dispatch"] = False
    payload["bounded_model_attempts"] = 0
    payload.pop("credit_pause_until", None)
    payload.pop("last_credit_stop_reason", None)
    baseline = _baseline_evidence(task)
    if baseline.get("commit_sha"):
        payload["preserved_baseline_commit_sha"] = baseline["commit_sha"]

    prov = str(task.get("assignee") or task.get("preferred_provider") or "cursor").lower()
    set_fields: dict[str, Any] = {
        "status": "claimed",
        "review_verdict": "RETRY_AUTHORIZED",
        "review_retry_generation": gen,
        "review_retry_authorized_at": now,
        "review_retry_authorized_by": actor,
        "payload": payload,
        "claim_error": "",
        "claim_error_detail": None,
        "consecutive_claim_failures": 0,
        "claim_backoff_until": None,
        "do_not_auto_dispatch": False,
        "headless_dispatch_attempts": 0,
        "bounded_model_attempts": 0,
        "updated_at": now,
    }
    db[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": set_fields,
            "$unset": {
                "headless_execution_pid": "",
                "headless_execution_finished_at": "",
                "headless_spawn_last": "",
                "pending_temporal_completion": "",
                "headless_last_result": "",
                "completion_gate_error": "",
                "verification_error": "",
                "resource_guard": "",
                "credit_pause_until": "",
            },
            "$inc": {"revision": 1},
        },
    )

    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    context_refresh: dict[str, Any] | None = None
    try:
        from inneros_core_runtime import agent_context_bootstrap as acb

        context_refresh = acb.refresh_ops_task_context(task, reason="authorize_review_continue")
    except Exception:
        context_refresh = {"ok": False, "skipped": "context_refresh_failed"}
    if not task.get("claim_token") and task.get("owner_authorized_at"):
        from inneros_core_runtime import interactive_ops_runner as ior

        if str(task.get("status") or "").lower() not in ior.CLAIM_STATUSES:
            db[OPS_TASKS_COL].update_one(
                {"task_id": tid},
                {"$set": {"status": f"awaiting_{prov}_claim", "updated_at": now}, "$inc": {"revision": 1}},
            )
        reclaim = ior.claim_ops_task(prov, task_id=tid, owner_approved=True, owner_actor=actor)
        if not reclaim.get("ok"):
            return {"ok": False, "error": "reclaim_failed", "task_id": tid, "claim": reclaim}
        task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or task

    temporal_out: dict[str, Any] | None = None
    try:
        from inneros_core_runtime.ops_temporal_recovery import reopen_ops_temporal_execution

        temporal_out = reopen_ops_temporal_execution(
            tid, reason="authorize_review_continue", actor=actor
        )
    except Exception as exc:
        temporal_out = {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:240]}

    spawn_out: dict[str, Any] | None = None
    if spawn_headless and prov == "cursor":
        from inneros_core_runtime import cursor_headless_dispatch as chd

        spawn_out = chd.spawn_headless_execute(tid, force_retry=True)
    elif spawn_headless and prov == "codex":
        from inneros_core_runtime import codex_headless_dispatch as cdx

        spawn_out = cdx.spawn_headless_execute(tid, force_retry=True)
    elif spawn_headless and prov == "antigravity":
        from inneros_core_runtime import antigravity_headless_dispatch as agd

        spawn_out = agd.spawn_headless_execute(tid, force_retry=True)
    elif spawn_headless and prov in {"meta", "muse"}:
        from inneros_core_runtime import meta_headless_dispatch as mhd

        spawn_out = mhd.spawn_headless_execute(tid, force_retry=True)
    elif spawn_headless and prov == "kiro":
        from inneros_core_runtime import interactive_provider_bounded_executor as ipbe

        spawn_out = ipbe.execute_claimed_task(tid, "kiro")

    return {
        "ok": True,
        "task_id": tid,
        "status": "claimed",
        "review_retry_generation": gen,
        "provider": prov,
        "spawn": spawn_out,
        "temporal": temporal_out,
        "owner_say_to_user_es": f"Reintento {gen} autorizado en la misma OPS {tid}. Sin nueva orden.",
        "context_refresh": context_refresh,
    }


def dismiss_duplicate_ops(duplicate_task_id: str, *, canonical_task_id: str, reason: str = "merged_into_canonical") -> dict[str, Any]:
    dup = (duplicate_task_id or "").strip()
    can = (canonical_task_id or "").strip()
    if not dup or not can:
        return {"ok": False, "error": "task_ids_required"}
    now = ralfia_time.now_utc_iso()
    db = mongo_store.get_db()
    db[OPS_TASKS_COL].update_one(
        {"task_id": dup},
        {
            "$set": {
                "status": "superseded",
                "superseded_by": can,
                "cancel_reason": reason,
                "updated_at": now,
            },
            "$inc": {"revision": 1},
        },
    )
    return {"ok": True, "duplicate": dup, "canonical": can}


def _notify_review_phase(task: dict[str, Any], *, verdict: str, entry: dict[str, Any]) -> None:
    try:
        from inneros_core_runtime import durable_coordination_spine as spine

        tid = str(task.get("task_id") or "")
        spine.create_durable_message(
            task_id=tid,
            workflow_id=str(task.get("workflow_id") or f"ops_task:{tid}"),
            run_id=str(task.get("run_id") or ""),
            correlation_id=str(task.get("correlation_id") or ""),
            sender=str(entry.get("reviewer_id") or "chatgpt"),
            recipient="cursor",
            subject=f"[OPS/REVIEW_{verdict}] {tid}",
            content=(
                f"review_verdict={verdict}\n"
                f"task_id={tid}\n"
                f"preserved_commit={entry.get('preserved_commit_sha')}\n"
                f"findings:\n{entry.get('findings', '')[:4000]}\n"
                "Misma OPS — usar authorize_review_continue antes de headless."
            ),
            metadata={"review": True, "verdict": verdict},
            idempotency_key=f"review:{tid}:{entry.get('attempt_id')}",
        )
    except Exception:
        pass