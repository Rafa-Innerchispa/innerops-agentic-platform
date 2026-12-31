"""Cursor interactive ops runner — claim, execute, complete (Composer pinned)."""

from __future__ import annotations

import os
import secrets
import socket
from datetime import datetime, timezone, timedelta
from typing import Any

from raphiia_openai import mongo_store

from inneros_core_runtime import cursor_execution_plane as cep
from inneros_core_runtime import execution_binding as eb
from inneros_core_runtime import ops_model_pin as omp
from inneros_core_runtime.coordination_live import OPS_TASKS_COL, _publish_task_event, heartbeat_ops_task
from inneros_core_runtime.ops_deploy_execution_pause import cursor_claimable_statuses

CURSOR_PINNED_MODEL = os.getenv("CURSOR_OPS_PINNED_MODEL", "composer-2.5-fast").strip()
LEASE_SECONDS = int(os.getenv("CURSOR_OPS_LEASE_SECONDS", "3600"))
CLAIM_STATUSES = cursor_claimable_statuses()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _lease_until() -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=LEASE_SECONDS)).isoformat()


def _host() -> str:
    return socket.gethostname()


def _lease_valid(task: dict[str, Any]) -> bool:
    lease = str(task.get("lease_until") or "").strip()
    if not lease:
        return True
    return lease >= _now()


def _validate_pinned_model(*, task: dict[str, Any] | None = None) -> dict[str, Any] | None:
    expected = CURSOR_PINNED_MODEL.strip()
    if not expected:
        return {"ok": False, "error": "CURSOR_OPS_PINNED_MODEL_unset"}
    err = omp.validate_pinned_model_fields(expected=expected, task=task)
    if err and err.get("error") == "pinned_model_unset":
        err["error"] = "CURSOR_OPS_PINNED_MODEL_unset"
    return err


def _validate_completion_evidence(status: str, evidence: dict[str, Any] | None) -> str | None:
    normalized = (status or "").strip().lower()
    if normalized != "completed":
        return None
    ev = dict(evidence or {})
    sha = str(ev.get("commit_sha") or ev.get("sha") or "").strip()
    if sha:
        return None
    files = int(ev.get("objective_files_count") or 0)
    paths = list(ev.get("objective_paths") or [])
    if files > 0 and paths:
        return None
    tests = ev.get("test_results") or {}
    exit_code = tests.get("exit_code")
    if exit_code is not None and int(exit_code) == 0 and tests.get("ok", True):
        return None
    return (
        "evidence_required_for_completed: commit_sha, objective_paths+count, "
        "or test_results.exit_code=0"
    )


def _evidence_to_agent_result(evidence: dict[str, Any], *, status: str) -> dict[str, Any]:
    ev = dict(evidence or {})
    tests = ev.get("test_results") or {}
    paths = [
        str(p).strip()
        for p in (ev.get("objective_paths") or ev.get("files_changed") or [])
        if str(p).strip()
    ]
    try:
        files_n = int(ev.get("objective_files_count") or 0)
    except (TypeError, ValueError):
        files_n = 0
    if files_n <= 0:
        files_n = len(paths)
    out: dict[str, Any] = {
        "files_count": files_n,
        "objective_files_count": files_n,
        "objective_paths": paths,
        "code_diff": str(ev.get("code_diff") or ev.get("notes") or "")[:4000],
        "test_results": tests,
        "commit_sha": ev.get("commit_sha") or ev.get("sha"),
        "cursor_completion_status": status,
        "completion_channel": "cursor_interactive",
        "response": ev.get("notes") or ev.get("summary") or "",
    }
    for key, val in ev.items():
        if key not in out:
            out[key] = val
    return out


CLAIM_ERROR_DETAIL_MAX_CHARS = 2000


def _compact_claim_details(details: dict[str, Any] | None) -> dict[str, Any] | None:
    """Bounded, JSON-safe diagnostic payload for failed claims.

    Keeps the decisive fields (error, paths, branches) verbatim and folds the
    rest into a truncated blob, so list_ops_tasks readers can diagnose a
    worktree/model failure without server access.
    """
    if not isinstance(details, dict) or not details:
        return None
    import json as _json

    out: dict[str, Any] = {}
    for key in ("error", "source_path", "source_repo", "repo", "worktree",
                "work_branch", "base_branch"):
        val = details.get(key)
        if val is not None and str(val).strip():
            out[key] = str(val)[:500]
    try:
        rest = {k: v for k, v in details.items() if k not in out}
        extra = _json.dumps(rest, default=str)
        if extra and extra != "{}":
            out["extra"] = extra[:1000]
    except Exception:
        pass
    if not out:
        return None
    try:
        while len(_json.dumps(out, default=str)) > CLAIM_ERROR_DETAIL_MAX_CHARS:
            if "extra" in out:
                out.pop("extra")
            elif len(out) > 1:
                out.popitem()
            else:
                return {"error": str(out.get("error") or "claim_failed")[:200]}
    except Exception:
        return {"error": str(details.get("error") or "claim_failed")[:200]}
    return out


CLAIM_FAILURE_TRIP_COUNT = 5
CLAIM_BACKOFF_BASE_SECONDS = 60
CLAIM_BACKOFF_MAX_SECONDS = 1800


def _parse_backoff_ts(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def claim_backoff_seconds(failures: int) -> int:
    n = max(1, int(failures or 1))
    return min(CLAIM_BACKOFF_BASE_SECONDS * (2 ** (n - 1)), CLAIM_BACKOFF_MAX_SECONDS)


def claim_backoff_blocked(task: dict[str, Any] | None) -> dict[str, Any] | None:
    """Retry-after details when a task sits inside claim-failure backoff, else None.

    Unparseable timestamps fail OPEN (never wedge a task forever on corrupt
    data); the trip counter in _release_claim bounds total failures anyway.
    """
    if not isinstance(task, dict):
        return None
    until = _parse_backoff_ts(task.get("claim_backoff_until"))
    if until is None:
        return None
    remaining = (until - datetime.now(timezone.utc)).total_seconds()
    if remaining <= 0:
        return None
    try:
        failures = int(task.get("consecutive_claim_failures") or 0)
    except (TypeError, ValueError):
        failures = 0
    return {"retry_after_seconds": int(remaining) + 1, "consecutive_claim_failures": failures}


def _release_claim(db, tid: str, *, reason: str, details: dict[str, Any] | None = None) -> None:
    from inneros_core_runtime.ops_awaiting_claim import awaiting_claim_status_for_task

    now = _now()
    task = db[OPS_TASKS_COL].find_one(
        {"task_id": tid},
        {"assignee": 1, "assigned_to": 1, "preferred_provider": 1, "owner": 1,
         "consecutive_claim_failures": 1},
    ) or {}
    try:
        failures = max(0, int(task.get("consecutive_claim_failures") or 0)) + 1
    except (TypeError, ValueError):
        failures = 1
    tripped = failures >= CLAIM_FAILURE_TRIP_COUNT
    detail = _compact_claim_details(details)
    unset_doc: dict[str, Any] = {
        "claim_token": "",
        "claimed_at": "",
        "lease_until": "",
        "claimed_by": "",
        "claim_host": "",
    }
    if tripped:
        status = "pending_human_review"
        claim_error = f"{reason[:200]}|claim_failures_exhausted:{failures}"
    else:
        status = awaiting_claim_status_for_task(task)
        claim_error = reason[:500]
    set_doc: dict[str, Any] = {
        "status": status,
        "updated_at": now,
        "claim_error": claim_error,
    }
    if not tripped:
        backoff_until = (
            datetime.now(timezone.utc) + timedelta(seconds=claim_backoff_seconds(failures))
        ).isoformat()
        set_doc["claim_backoff_until"] = backoff_until
    if detail is None:
        unset_doc["claim_error_detail"] = ""
    else:
        set_doc["claim_error_detail"] = detail
    db[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {"$set": set_doc, "$unset": unset_doc,
         "$inc": {"revision": 1, "consecutive_claim_failures": 1}},
    )
    if tripped and failures == CLAIM_FAILURE_TRIP_COUNT:
        try:
            from inneros_core_runtime.notifications.ops_task_alerts import (
                notify_claim_failures_exhausted,
            )

            notify_claim_failures_exhausted(
                {"task_id": tid, "status": status, "claim_error": claim_error},
                failures=failures,
                reason=reason,
            )
        except Exception:
            pass


# Only immutable closures — owner may still cancel failed/blocked/partial/verification.
CANCEL_IDEMPOTENT_TERMINAL = frozenset(
    {"completed", "done", "cancelled", "canceled", "superseded", "archived"}
)
# Back-compat for owner channels that treat only closed rows as non-cancellable.
CANCEL_TERMINAL_STATUSES = CANCEL_IDEMPOTENT_TERMINAL
_ACTIVE_CLAIM_STATUSES = frozenset({"claimed", "in_progress", "running"})


def cancel_ops_task(
    task_id: str,
    *,
    owner_actor: str = "RAFAEL",
    reason: str = "owner_cancel",
    channel: str | None = None,
    known_task: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Owner-ordered cancel with active-claim eviction (provider-agnostic).

    Moves any non-terminal task to ``cancelled``, invalidates a live
    lease/claim token, and sets ``execution_stop`` so schedulers, autopilots
    and dispatchers never respawn it. The caller is responsible for the
    Temporal ``cancel`` signal; this function owns the Mongo projection.
    Safe to call on terminal tasks (idempotent no-op report).
    """
    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    prev = dict(known_task or {})
    prev_status = str(prev.get("status") or "").lower()
    if prev and prev_status in CANCEL_IDEMPOTENT_TERMINAL:
        return {"ok": True, "task_id": tid, "status": prev_status, "evicted": False, "already_terminal": True}
    db = mongo_store.get_db()
    now = _now()
    set_doc: dict[str, Any] = {
        "status": "cancelled",
        "cancelled_at": now,
        "cancelled_by": owner_actor,
        "cancel_reason": str(reason or "owner_cancel")[:500],
        "cancellation_requested_at": now,
        "cancellation_requested_by": owner_actor,
        "execution_stop": True,
        "updated_at": now,
    }
    if channel:
        set_doc["cancellation_channel"] = str(channel)[:64]
    res = db[OPS_TASKS_COL].update_one(
        {"task_id": tid, "status": {"$nin": sorted(CANCEL_IDEMPOTENT_TERMINAL)}},
        {
            "$set": set_doc,
            "$unset": {
                "claim_token": "",
                "claimed_by": "",
                "claimed_at": "",
                "lease_until": "",
                "claim_host": "",
                "headless_execution_started_at": "",
                "headless_execution_pid": "",
                "headless_execution_host": "",
            },
            "$inc": {"revision": 1},
        },
    )
    matched = getattr(res, "matched_count", 1)
    if matched == 0:
        cur = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0, "status": 1, "claim_token": 1}) or {}
        if not cur:
            return {"ok": False, "error": "task_not_found", "task_id": tid}
        cur_status = str(cur.get("status") or "").lower()
        if cur_status in CANCEL_IDEMPOTENT_TERMINAL:
            return {"ok": True, "task_id": tid, "status": cur_status, "evicted": False, "already_terminal": True}
        return {"ok": False, "error": "cancel_conflict", "task_id": tid, "status": cur_status}
    evicted = bool(str(prev.get("claim_token") or "").strip()) or prev_status in _ACTIVE_CLAIM_STATUSES
    try:
        _publish_task_event(
            "task.cancelled",
            {**prev, "task_id": tid, "status": "cancelled"},
            actor=str(owner_actor or "RAFAEL"),
            status="cancelled",
            payload={"previous_status": prev_status, "evicted": evicted, "reason": reason, "channel": channel},
        )
    except Exception:
        pass
    return {"ok": True, "task_id": tid, "status": "cancelled", "evicted": evicted, "previous_status": prev_status}


def renew_ops_lease(task_id: str, claim_token: str, *, lease_seconds: int | None = None) -> dict[str, Any]:
    tid = (task_id or "").strip()
    tok = (claim_token or "").strip()
    if not tid or not tok:
        return {"ok": False, "error": "task_id_and_claim_token_required"}
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid, "claim_token": tok}, {"_id": 0})
    if not task:
        return {"ok": False, "error": "claim_token_mismatch_or_task_missing", "task_id": tid}
    assignee = str(task.get("claimed_by") or task.get("assignee") or "").lower()
    if assignee and assignee not in {"cursor", ""}:
        return {"ok": False, "error": "renew_cursor_lease_wrong_assignee", "task_id": tid}
    sec = int(lease_seconds or LEASE_SECONDS)
    until = (datetime.now(timezone.utc) + timedelta(seconds=sec)).isoformat()
    now = _now()
    live = {**task, "status": "in_progress", "lease_until": until}
    proj = eb.live_claim_projection_updates(live)
    set_doc = {
        "lease_until": until,
        "updated_at": now,
        "status": "in_progress",
        **proj.get("$set", {}),
    }
    upd: dict[str, Any] = {"$set": set_doc, "$inc": {"revision": 1}}
    if proj.get("$unset"):
        upd["$unset"] = proj["$unset"]
    db[OPS_TASKS_COL].update_one({"task_id": tid, "claim_token": tok}, upd)
    heartbeat_ops_task(tid, actor="cursor", phase="lease_renewed", last_progress=f"lease extended {sec}s")
    return {"ok": True, "task_id": tid, "lease_until": until}


def list_claimable_ops_tasks(*, limit: int = 10, correlation_id: str | None = None) -> dict[str, Any]:
    db = mongo_store.get_db()
    filt: dict[str, Any] = {
        "$or": [
            {"status": {"$in": sorted(CLAIM_STATUSES)}},
            {
                "status": "running",
                "assignee": "cursor",
                "claim_token": {"$exists": False},
            },
        ],
        "$and": [
            {
                "$or": [
                    {"assignee": "cursor"},
                    {"assigned_to": "cursor"},
                    {"preferred_provider": "cursor"},
                    {"owner": "cursor"},
                ]
            }
        ],
    }
    if correlation_id:
        filt["correlation_id"] = correlation_id.strip()
    rows = list(db[OPS_TASKS_COL].find(filt, {"_id": 0}).sort("created_at", -1).limit(max(1, min(limit, 50))))
    return {
        "ok": True,
        "count": len(rows),
        "pinned_model": CURSOR_PINNED_MODEL,
        "tasks": [
            {
                "task_id": t.get("task_id"),
                "title": t.get("title"),
                "status": t.get("status"),
                "correlation_id": t.get("correlation_id"),
                "repo": t.get("repo"),
                "work_branch": t.get("work_branch"),
                "owner_authorized": bool(t.get("owner_authorized_at")),
            }
            for t in rows
        ],
    }


def authorize_ops_task_for_cursor(
    task_id: str,
    *,
    owner_actor: str = "RAFAEL",
    channel: str = "explicit",
) -> dict[str, Any]:
    """Owner gate — call from WhatsApp/voz/UI before Cursor spends credits."""
    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    db = mongo_store.get_db()
    now = _now()
    # Scoped, idempotent owner grant: never authorize another provider's task,
    # terminal task, or a task that already belongs to a running claim.
    owner = "cursor"
    doc = db[OPS_TASKS_COL].find_one_and_update(
        {"task_id": tid,
         "assignee": owner,
         "status": {"$nin": ["completed", "done", "failed", "cancelled", "superseded", "archived"]},
         "claim_token": {"$exists": False}},
        {"$set": {
            "owner_authorized_at": now,
            "owner_authorized_by": owner_actor,
            "owner_authorization_channel": channel,
            "updated_at": now,
        }},
        return_document=True,
    )
    if not doc:
        return {"ok": False, "error": "task_not_found", "task_id": tid}
    return {
        "ok": True,
        "task_id": tid,
        "owner_authorized_at": now,
        "message": "Autorizado. Cursor puede claim_ops_task con owner_approved=true.",
    }


def claim_ops_task(
    *,
    task_id: str | None = None,
    correlation_id: str | None = None,
    owner_approved: bool = False,
    owner_actor: str = "RAFAEL",
    owner_channel: str = "",
) -> dict[str, Any]:
    """Exclusive claim for active Cursor session (Composer model pinned)."""
    # A task claim must never mint a fake IDE heartbeat. Only an actual
    # authenticated Cursor session or a usable headless SDK key may execute.
    classified = cep.classify_cursor_execution()
    headless_exec = os.getenv("INNEROS_CURSOR_HEADLESS_EXECUTE", "1").strip().lower() in {"1", "true", "yes"}
    if classified.get("execution_classification") not in {"partial", "headless_ready"}:
        try:
            from inneros_core_runtime import cursor_api_credentials as cac

            if headless_exec and cac.cursor_api_key_status().get("present"):
                classified = {**classified, "execution_classification": "headless_ready", "headless_sdk_bypass": True}
            else:
                return {
                    "ok": False,
                    "error": "cursor_session_not_ready",
                    "classification": classified,
                    "hint": (
                        "Requiere consumidor Cursor auténtico (cursor_inbox_consumer / sesión IDE) "
                        "o headless SDK habilitado."
                    ),
                }
        except Exception:
            return {
                "ok": False,
                "error": "cursor_session_not_ready",
                "classification": classified,
            }

    db = mongo_store.get_db()
    filt: dict[str, Any] = {
        "$or": [
            {"status": {"$in": sorted(CLAIM_STATUSES)}},
            {
                "status": "running",
                "assignee": "cursor",
                "claim_token": {"$exists": False},
            },
        ],
        "$and": [
            {
                "$or": [
                    {"assignee": "cursor"},
                    {"assigned_to": "cursor"},
                    {"preferred_provider": "cursor"},
                ]
            }
        ],
    }
    if task_id:
        filt = {"task_id": task_id.strip(), **filt}
    elif correlation_id:
        filt["correlation_id"] = correlation_id.strip()

    task = db[OPS_TASKS_COL].find_one(filt, sort=[("created_at", -1)])
    if not task:
        return {"ok": False, "error": "no_claimable_task", "filter": filt}

    tid = str(task.get("task_id") or "")
    from inneros_core_runtime import cursor_headless_lanes as _lanes

    allowed, route_reason = _lanes.should_this_node_run_task(task)
    if not allowed:
        return {
            "ok": False,
            "error": "execution_host_routing",
            "reason": route_reason,
            "task_id": tid,
        }
    from inneros_core_runtime.interactive_ops_runner import owner_approval_is_trusted

    authorized = bool(task.get("owner_authorized_at")) or owner_approval_is_trusted(
        owner_approved=owner_approved, owner_actor=owner_actor, channel=owner_channel
    )
    if not authorized:
        return {
            "ok": False,
            "error": "owner_approval_required",
            "task_id": tid,
            "title": task.get("title"),
            "hint": (
                "Autoriza con cursor_authorize_ops_task (canal verificado del owner) "
                "o claim con owner_approved=true desde WhatsApp/voz."
            ),
        }
    backoff = claim_backoff_blocked(task)
    if backoff is not None:
        return {"ok": False, "error": "claim_backoff_active", "task_id": tid, **backoff}

    token = secrets.token_hex(8)
    now = _now()
    claim_filter: dict[str, Any] = {
        "task_id": tid,
        "$or": [
            {"status": {"$in": sorted(CLAIM_STATUSES)}},
            {"status": "running", "assignee": "cursor", "claim_token": {"$exists": False}},
        ],
    }
    claimed = db[OPS_TASKS_COL].find_one_and_update(
        claim_filter,
        {
            "$set": {
                "status": "claimed",
                "claimed_at": now,
                "claimed_by": "cursor",
                "claim_token": token,
                "claim_host": _host(),
                "lease_until": _lease_until(),
                "execution_lane": "cursor_interactive",
                "preferred_provider": "cursor",
                "preferred_model": CURSOR_PINNED_MODEL,
                "effective_model": CURSOR_PINNED_MODEL,
                "runner": "cursor_interactive",
                "updated_at": now,
                # Never mint durable authorization here. A claim is not a grant:
                # writing owner_authorized_at from this path made a single forged
                # claim permanently authorize the task, surviving the claim itself.
                "owner_authorized_at": task.get("owner_authorized_at"),
                "owner_authorized_by": task.get("owner_authorized_by"),
            },
            "$unset": {
                "consecutive_claim_failures": "",
                "claim_backoff_until": "",
                "claim_error": "",
                "claim_error_detail": "",
                "lifecycle_repair": "",
                "remediation_due_at": "",
                "remediation_reason": "",
                "headless_execution_finished_at": "",
            },
            "$inc": {"revision": 1},
        },
        return_document=True,
    )
    if not claimed:
        return {"ok": False, "error": "claim_conflict", "task_id": tid}

    model_err = _validate_pinned_model(task=claimed)
    if model_err:
        _release_claim(db, tid, reason=str(model_err.get("error")), details=model_err)
        return {**model_err, "task_id": tid}

    worktree_path = ""
    worktree_error: dict[str, Any] | None = None
    from inneros_core_runtime import interactive_ops_runner as ior
    from inneros_core_runtime import ops_worktree_policy as owp

    repo = owp.resolve_worktree_repo(claimed, inferred=ior._infer_repo_from_task(claimed))
    if repo:
        from inneros_core_runtime import local_execution_plane as lep

        branch = str(claimed.get("work_branch") or f"cursor/ops-{tid.replace('ops_', '')}")
        from inneros_core_runtime.interactive_ops_runner import _claim_worktree_with_retry

        wt = _claim_worktree_with_retry(
            repo=repo,
            base_branch=str(claimed.get("base_ref") or "main"),
            work_branch=branch,
            actor="cursor",
            task_id=tid,
            correlation_id=str(claimed.get("correlation_id") or tid),
            idempotency_key=f"cursor-claim-{tid}",
        )
        if wt.get("ok"):
            worktree_path = str(wt.get("worktree") or "")
        else:
            worktree_error = wt
        if not worktree_path:
            _release_claim(db, tid, reason="worktree_create_failed", details=worktree_error)
            return {
                "ok": False,
                "error": "worktree_required",
                "task_id": tid,
                "repo": repo,
                "details": worktree_error or {"error": "empty_worktree_path"},
            }
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "claim_token": token},
            {"$set": {"worktree": worktree_path, "updated_at": _now()}},
        )

    from inneros_core_runtime import durable_coordination_spine

    handoff_payload = {
        "claim_token": token,
        "status": "claimed",
        "claim_host": _host(),
        "worktree": worktree_path,
        "preferred_model": CURSOR_PINNED_MODEL,
        "effective_model": CURSOR_PINNED_MODEL,
        "owner_approved": True,
        "owner_authorized_at": claimed.get("owner_authorized_at"),
    }
    temporal_handoff = durable_coordination_spine.ensure_task_workflow_then_signal(
        claimed,
        "cursor_claim_handoff",
        handoff_payload,
        workflow_id=str(claimed.get("workflow_id") or ""),
    )
    if not temporal_handoff.get("ok"):
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "claim_token": token},
            {
                "$set": {
                    "claim_error": "temporal_handoff_failed",
                    "claim_error_detail": str(temporal_handoff.get("error") or temporal_handoff)[:400],
                    "updated_at": _now(),
                }
            },
        )

    _publish_task_event(
        "task.claimed",
        claimed,
        actor="cursor",
        status="claimed",
        payload={
            "claim_token": token,
            "host": _host(),
            "model": CURSOR_PINNED_MODEL,
            "worktree": worktree_path,
        },
    )
    live = {
        **claimed,
        "owner_approved": True,
        "assignee": "cursor",
        "status": "in_progress",
        "claim_token": token,
    }
    proj = eb.live_claim_projection_updates(live)
    set_doc = {
        "status": "in_progress",
        "execution_started_at": now,
        "updated_at": now,
        **proj.get("$set", {}),
    }
    upd: dict[str, Any] = {"$set": set_doc, "$inc": {"revision": 1}}
    if proj.get("$unset"):
        upd["$unset"] = proj["$unset"]
    db[OPS_TASKS_COL].update_one({"task_id": tid, "claim_token": token}, upd)
    heartbeat_ops_task(
        tid,
        actor="cursor",
        phase="in_progress",
        current_step="cursor_interactive",
        last_progress=f"Claimed on {_host()} model={CURSOR_PINNED_MODEL}",
    )
    from inneros_core_runtime import ops_task_requirements as otr

    requirements_checkpoint = otr.process_checkpoint_amendments(tid, actor="cursor")

    binding = eb.resolve_execution_binding(live)
    try:
        from inneros_core_runtime.memory import agent_messages as _am

        dispatch_ack = _am.ack_dispatch_messages_for_task(tid, "cursor")
    except Exception:
        dispatch_ack = {"ok": False, "error": "ack_helper_failed", "acked": []}
    result: dict[str, Any] = {
        "ok": True,
        "task_id": tid,
        "claim_token": token,
        "lease_until": claimed.get("lease_until"),
        "pinned_model": CURSOR_PINNED_MODEL,
        "model_policy": "CURSOR_OPS_PINNED_MODEL; no Auto/Max/Ultra",
        "worktree": worktree_path,
        "repo": repo,
        "work_branch": claimed.get("work_branch"),
        "title": claimed.get("title"),
        "objective": (claimed.get("objective") or claimed.get("title") or "")[:4000],
        "checklist": claimed.get("checklist") or [],
        "correlation_id": claimed.get("correlation_id"),
        "execution_binding": binding,
        "temporal_handoff": temporal_handoff,
        "session": classified.get("interactive_session"),
        "requirements_checkpoint": requirements_checkpoint,
        "dispatch_ack": dispatch_ack,
    }
    payload = claimed.get("payload") if isinstance(claimed.get("payload"), dict) else {}
    suppress_headless = bool(
        payload.get("headless_spawn_suppressed")
        or payload.get("fleet_canary_direct_bounded")
        or str(claimed.get("from_agent") or "") == "inneros_fleet_canary_matrix"
    )
    if (
        not suppress_headless
        and os.getenv("INNEROS_CURSOR_SPAWN_ON_CLAIM", "1").strip().lower() in {"1", "true", "yes"}
    ):
        from inneros_core_runtime.cursor_headless_dispatch import spawn_headless_execute

        result["headless_spawn"] = spawn_headless_execute(tid)
    return result


def complete_ops_task(
    task_id: str,
    *,
    claim_token: str,
    status: str = "completed",
    evidence: dict[str, Any] | None = None,
    commit_sha: str | None = None,
) -> dict[str, Any]:
    tid = (task_id or "").strip()
    tok = (claim_token or "").strip()
    if not tid or not tok:
        return {"ok": False, "error": "task_id_and_claim_token_required"}
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid, "claim_token": tok})
    if not task:
        return {"ok": False, "error": "claim_token_mismatch_or_task_missing", "task_id": tid}

    if not _lease_valid(task):
        return {"ok": False, "error": "lease_expired", "task_id": tid, "lease_until": task.get("lease_until")}

    model_err = _validate_pinned_model(task=task)
    if model_err:
        return {**model_err, "task_id": tid}

    normalized = (status or "completed").strip().lower()
    if normalized not in {"completed", "failed", "blocked"}:
        return {"ok": False, "error": "invalid_status", "allowed": ["completed", "failed", "blocked"]}

    from inneros_core_runtime import ops_task_requirements as otr

    amend_block = otr.completion_blocked_by_amendments(tid)
    if normalized == "completed" and amend_block.get("blocked"):
        return {
            "ok": False,
            "error": amend_block["error"],
            "task_id": tid,
            "pending_amendments": amend_block["pending"],
        }

    now = _now()
    ev = dict(evidence or {})
    if commit_sha:
        ev["commit_sha"] = commit_sha.strip()
    ev.setdefault("completed_by", "cursor")
    ev.setdefault("effective_model", task.get("effective_model") or CURSOR_PINNED_MODEL)
    ev.setdefault("host", _host())

    ev_err = _validate_completion_evidence(normalized, ev)
    if ev_err:
        return {"ok": False, "error": ev_err, "task_id": tid}

    from inneros_core_runtime import durable_coordination_spine
    from inneros_core_runtime import ops_deploy_execution_pause as odep

    gate_hint = str(ev.get("notes") or ev.get("pause_reason") or ev.get("verification_error") or "")
    # Stop BEFORE Temporal verification when a task includes a production deploy
    # but the worker only supplied code/tests rather than observed host receipts.
    if normalized == "completed" and odep.completion_requires_deploy_pause(task, ev):
        normalized = odep.STATUS_AWAITING_DEPLOY
        gate_hint = "deployment_requires_observed_host_mutation"
    agent_result = _evidence_to_agent_result(ev, status=normalized)
    if normalized in {"failed", "blocked"}:
        agent_result["blocked"] = True
        pause_status = odep.classify_terminal_pause_status(task, gate_hint)
        if pause_status in {odep.STATUS_AWAITING_DEPLOY, odep.STATUS_BLOCKED_CAUSE}:
            normalized = pause_status

    signal_payload = {
        "submitted": True,
        "status": normalized,
        "agent_result": agent_result,
        "evidence": ev,
        "claim_token": tok,
        "actor": "cursor",
        "at": now,
    }
    wf_id = str(task.get("workflow_id") or "")
    from inneros_core_runtime import ops_temporal_authority as ota

    claim_sig = ota.ensure_temporal_has_claim_token(task, claim_token=tok)
    if not claim_sig.get("ok"):
        return {
            "ok": False,
            "error": "temporal_claim_handoff_failed",
            "task_id": tid,
            "details": claim_sig,
            "hint": "Temporal sigue en awaiting_cursor_claim: el complete se ignora hasta cursor_claim_handoff.",
        }
    temporal = durable_coordination_spine.ensure_task_workflow_then_signal(
        task,
        "cursor_execution_complete",
        signal_payload,
        workflow_id=wf_id,
    )
    _temporal_err = str(temporal.get("error") or "").lower()
    allow_reopen = normalized == "completed" and not odep.execution_automation_frozen(task)
    if not temporal.get("ok") and allow_reopen and (
        "already completed" in _temporal_err or "workflow not found" in _temporal_err
    ):
        from inneros_core_runtime.ops_temporal_recovery import reopen_ops_temporal_execution

        reopened = reopen_ops_temporal_execution(
            tid,
            reason="auto_reopen_terminal_workflow_for_completion",
            actor="cursor_ops_runner",
        )
        if reopened.get("ok") and not reopened.get("skipped"):
            task = db[OPS_TASKS_COL].find_one({"task_id": tid, "claim_token": tok}) or task
            wf_id = str(task.get("workflow_id") or wf_id)
            temporal = durable_coordination_spine.signal_task_workflow(
                tid,
                "cursor_execution_complete",
                signal_payload,
                workflow_id=wf_id,
            )
    if not temporal.get("ok") and normalized not in {odep.STATUS_AWAITING_DEPLOY, odep.STATUS_BLOCKED_CAUSE}:
        return {
            "ok": False,
            "error": "temporal_completion_signal_failed",
            "task_id": tid,
            "details": temporal,
            "hint": "El workflow Temporal debe estar vivo (handoff Cursor). No se escribió completed en Mongo.",
        }

    if normalized in {"failed", "blocked"}:
        # Preserve ordinary terminal failures instead of freezing all retryable cases.
        # The DevSwarm bounded retry policy remains responsible for requeue decisions.
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "claim_token": tok},
            {"$set": {"status": normalized, "executed_at": now,
                      "updated_at": now, "candidate_evidence": ev,
                      "candidate_agent_result": agent_result},
             "$inc": {"revision": 1}},
        )
        _publish_task_event("task.execution_failed", task, actor="cursor",
                            status=normalized, payload={"evidence": ev, "temporal": temporal})
        try:
            from inneros_core_runtime import productivity_metrics as _pm

            _pm.record_task_completion(task, outcome=normalized, requested=status)
        except Exception:
            pass
        return {"ok": True, "task_id": tid, "status": normalized,
                "evidence": ev, "temporal": temporal}

    if normalized in {odep.STATUS_AWAITING_DEPLOY, odep.STATUS_BLOCKED_CAUSE}:
        pause_patch = odep.build_pause_mongo_patch(task, gate_message=gate_hint, evidence=ev, actor="cursor")
        pause_patch["executed_at"] = now
        pause_patch["completion_submitted_at"] = now
        pause_patch["candidate_agent_result"] = agent_result
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "claim_token": tok},
            {
                "$set": pause_patch,
                "$inc": {"revision": 1},
                "$unset": {
                    "headless_execution_started_at": "",
                    "headless_execution_pid": "",
                    "headless_execution_unit": "",
                },
            },
        )
        final_status = str(pause_patch.get("status") or normalized)
        heartbeat_ops_task(
            tid,
            actor="cursor",
            phase="blocked",
            current_step="cursor_execution_paused",
            last_progress=str(pause_patch.get("blocked_with_cause") or "")[:200],
        )
        _publish_task_event(
            "task.deploy_pause",
            {**task, **pause_patch},
            actor="cursor",
            status=final_status,
            payload={"evidence": ev, "temporal": temporal, "gate_message": gate_hint},
        )
        try:
            from inneros_core_runtime import productivity_metrics as _pm

            _pm.record_task_completion(task, outcome=final_status, requested=status)
        except Exception:
            pass
        return {
            "ok": True,
            "task_id": tid,
            "status": final_status,
            "evidence": ev,
            "temporal": temporal,
            "paused": True,
            "blocked_with_cause": pause_patch.get("blocked_with_cause"),
            "message": "Gate fail-closed: pausa durable sin re-cola ni respawn automático.",
        }

    db[OPS_TASKS_COL].update_one(
        {"task_id": tid, "claim_token": tok},
        {
            "$set": {
                "status": "verification",
                "executed_at": now,
                "updated_at": now,
                "completion_submitted_at": now,
                "candidate_evidence": ev,
                "candidate_agent_result": agent_result,
                "headless_execution_finished_at": task.get("headless_execution_finished_at") or now,
            },
            "$inc": {"revision": 1},
            "$unset": {
                "headless_execution_pid": "",
                "headless_execution_unit": "",
            },
        },
    )
    heartbeat_ops_task(
        tid,
        actor="cursor",
        phase="executed",
        current_step="cursor_execution_complete",
        last_progress="Evidence submitted; awaiting Temporal verification gate",
    )
    _publish_task_event(
        "task.verification",
        {**task, "status": "verification"},
        actor="cursor",
        status="verification",
        payload={"evidence": ev, "temporal": temporal},
    )
    try:
        from inneros_core_runtime import productivity_metrics as _pm

        _pm.record_task_completion(task, outcome="verification", requested=status)
    except Exception:
        pass
    return {
        "ok": True,
        "task_id": tid,
        "status": "verification",
        "evidence": ev,
        "temporal": temporal,
        "message": "Evidencia enviada a Temporal; estado final tras gate de verificación.",
    }
