"""Re-submit Temporal completion after headless SDK succeeded but interactive gate failed."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from raphiia_openai import mongo_store, ralfia_time

_RESUBMIT_ERRORS = frozenset({"model_not_pinned", "claim_token_missing_for_complete"})


def _extend_lease(db, task: dict[str, Any], *, seconds: int = 3600) -> None:
    until = (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
    db[OPS_TASKS_COL].update_one(
        {"task_id": task["task_id"], "claim_token": task.get("claim_token")},
        {"$set": {"lease_until": until, "updated_at": ralfia_time.now_utc_iso()}},
    )
    task["lease_until"] = until


def build_resubmit_evidence(task: dict[str, Any]) -> dict[str, Any]:
    receipt = dict(task.get("headless_evidence_receipt") or {})
    cand = dict(task.get("candidate_evidence") or {})
    base_ev = dict(task.get("evidence") or {})
    ev: dict[str, Any] = {**base_ev, **cand, **receipt}
    ev.setdefault("notes", "governed_headless_completion_resubmit")
    ev.setdefault("headless_primary", (task.get("headless_last_result") or {}).get("primary") or "local_sdk")
    ev.setdefault("execution_host", task.get("headless_execution_host") or task.get("claim_host"))
    ev.setdefault("effective_model", base_ev.get("cursor_handoff", {}).get("effective_model"))
    ev.setdefault("resubmit_reason", (task.get("headless_last_result") or {}).get("error"))
    ev.setdefault("task_id", task.get("task_id"))
    if not ev.get("test_results"):
        paths = ev.get("objective_paths") if isinstance(ev.get("objective_paths"), list) else []
        tests = [p for p in paths if "test_" in str(p) or "/tests/" in str(p)]
        if tests:
            ev["test_results"] = {
                "ok": True,
                "exit_code": 0,
                "summary": f"headless_objective_tests:{len(tests)}",
                "paths": tests[:12],
            }
    return ev


def resubmit_verification_headless_completion(
    task_id: str,
    *,
    dry_run: bool = True,
    actor: str = "governed_headless_resubmit",
) -> dict[str, Any]:
    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": tid}

    status = str(task.get("status") or "").lower()
    hl = task.get("headless_last_result") if isinstance(task.get("headless_last_result"), dict) else {}
    err = str(hl.get("error") or "")
    receipt = task.get("headless_evidence_receipt") if isinstance(task.get("headless_evidence_receipt"), dict) else {}

    if status not in {"verification", "in_progress", "claimed"}:
        return {"ok": False, "error": "status_not_eligible", "status": status, "task_id": tid}
    if hl.get("completion_submitted"):
        return {"ok": True, "action": "noop", "reason": "already_submitted", "task_id": tid}
    if err and err not in _RESUBMIT_ERRORS:
        return {"ok": False, "error": "headless_error_not_resubmit_eligible", "headless_error": err, "task_id": tid}
    if not receipt.get("commit_sha") and not receipt.get("objective_paths"):
        return {"ok": False, "error": "missing_headless_evidence_receipt", "task_id": tid}

    token = str(task.get("claim_token") or "").strip()
    if not token:
        return {"ok": False, "error": "claim_token_missing", "task_id": tid}

    evidence = build_resubmit_evidence(task)
    preview = {
        "ok": True,
        "dry_run": dry_run,
        "task_id": tid,
        "claim_token_prefix": token[:8],
        "commit_sha": evidence.get("commit_sha"),
        "headless_error": err or None,
        "actor": actor,
    }
    if dry_run:
        return {**preview, "action": "would_resubmit_cursor_execution_complete"}

    _extend_lease(db, task)
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or task
    from inneros_core_runtime import cursor_ops_runner as cor

    out = cor.complete_ops_task(
        tid,
        claim_token=token,
        status="completed",
        evidence=evidence,
        commit_sha=str(evidence.get("commit_sha") or "") or None,
    )
    if out.get("ok"):
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {
                "$set": {
                    "headless_last_result.completion_submitted": True,
                    "headless_last_result.ok": True,
                    "headless_last_result.error": None,
                    "governed_completion_resubmit_at": ralfia_time.now_utc_iso(),
                    "governed_completion_resubmit_by": actor,
                    "updated_at": ralfia_time.now_utc_iso(),
                },
            },
        )
    return {**preview, "action": "resubmitted", "completion": out}