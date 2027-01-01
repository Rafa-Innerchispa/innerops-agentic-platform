"""Temporal is lifecycle authority for ops_*; Mongo is the board, not the gate.

Lease recovery and autopilot must not revert a claim that OpsTaskWorkflow still
holds (cursor_interactive / claimed). That split is what made Carril B look
awaiting_cursor_claim while Temporal was still waiting for complete.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime.ops_awaiting_claim import awaiting_claim_status_for_task
from raphiia_openai import mongo_store

LIVE_CLAIM_PHASES = frozenset({"cursor_interactive"})
LIVE_CLAIM_STATUSES = frozenset({"claimed", "in_progress", "running", "verification"})
AWAITING_HANDOFF_PHASES = frozenset({"awaiting_cursor_handoff", "execution_binding_blocked"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().isoformat()


def workflow_id_for_task(task: dict[str, Any] | None, *, task_id: str = "") -> str:
    row = dict(task or {})
    tid = str(task_id or row.get("task_id") or "").strip()
    stored = str(row.get("workflow_id") or "").strip()
    gen = 0
    try:
        gen = int(row.get("workflow_generation") or 0)
    except (TypeError, ValueError):
        gen = 0
    if tid and gen > 0:
        generated = f"ops_task:{tid}:g{gen}"
        if stored.endswith(f":g{gen}"):
            return stored
        return generated
    if stored:
        return stored
    return f"ops_task:{tid}" if tid else ""


def temporal_holds_interactive_claim(auth: dict[str, Any] | None) -> bool:
    """True when the durable workflow already accepted a claim token."""
    row = dict(auth or {})
    if not row.get("checked") or not row.get("is_running"):
        return False
    status = str(row.get("status") or "").strip().lower()
    phase = str(row.get("phase") or "").strip().lower()
    if status.startswith("awaiting_") or phase in AWAITING_HANDOFF_PHASES:
        return False
    if phase in LIVE_CLAIM_PHASES:
        return True
    return status in LIVE_CLAIM_STATUSES


def temporal_awaiting_interactive_claim(auth: dict[str, Any] | None) -> bool:
    """True when the workflow is alive but still blocked on cursor_claim_handoff."""
    row = dict(auth or {})
    if not row.get("checked") or not row.get("is_running"):
        return False
    handoff = row.get("cursor_handoff") if isinstance(row.get("cursor_handoff"), dict) else {}
    if str(handoff.get("claim_token") or "").strip():
        return False
    status = str(row.get("status") or "").strip().lower()
    phase = str(row.get("phase") or "").strip().lower()
    return status.startswith("awaiting_") or phase in AWAITING_HANDOFF_PHASES


def claim_handoff_payload(task: dict[str, Any] | None, *, claim_token: str = "") -> dict[str, Any]:
    row = dict(task or {})
    token = str(claim_token or row.get("claim_token") or "").strip()
    return {
        "claim_token": token,
        "status": "claimed",
        "claim_host": str(row.get("claim_host") or ""),
        "worktree": str(row.get("worktree") or ""),
        "preferred_provider": str(row.get("preferred_provider") or row.get("assignee") or ""),
        "preferred_model": row.get("preferred_model") or row.get("effective_model"),
        "effective_model": row.get("effective_model") or row.get("preferred_model"),
        "owner_approved": True,
        "owner_authorized_at": row.get("owner_authorized_at"),
    }


def ensure_temporal_has_claim_token(
    task: dict[str, Any] | None,
    *,
    claim_token: str = "",
    signal_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Push Mongo's claim token into Temporal. Safe to call twice (same token)."""
    row = dict(task or {})
    tid = str(row.get("task_id") or "").strip()
    token = str(claim_token or row.get("claim_token") or "").strip()
    if not tid or not token:
        return {"ok": False, "error": "task_id_and_claim_token_required", "task_id": tid}
    payload = claim_handoff_payload(row, claim_token=token)
    wf = workflow_id_for_task(row, task_id=tid)
    if signal_fn is None:
        from inneros_core_runtime import durable_coordination_spine

        out = durable_coordination_spine.ensure_task_workflow_then_signal(
            row,
            "cursor_claim_handoff",
            payload,
            workflow_id=wf,
        )
        err = str((out or {}).get("error") or "").lower()
        if (out or {}).get("ok") or (
            "already completed" not in err and "workflow not found" not in err
        ):
            return out
        from inneros_core_runtime.ops_temporal_recovery import reopen_ops_temporal_execution

        reopened = reopen_ops_temporal_execution(
            tid, reason="claim_handoff_terminal_workflow", actor="ops_temporal_authority"
        )
        if not reopened.get("ok"):
            return {**(out or {}), "reopen": reopened}
        wf = str(reopened.get("workflow_id") or wf)
        row["workflow_id"] = wf
        sig = durable_coordination_spine.signal_task_workflow(
            tid, "cursor_claim_handoff", payload, workflow_id=wf
        )
        if isinstance(sig, dict):
            sig.setdefault("workflow_id", wf)
        return sig
    out = signal_fn(row, "cursor_claim_handoff", payload)
    return dict(out or {}) if isinstance(out, dict) else {"ok": False, "error": "signal_fn_invalid"}


def query_workflow_authority(
    task: dict[str, Any] | None = None,
    *,
    task_id: str = "",
    query_fn: Callable[..., Any] | None = None,
    inspect_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Read-only Temporal describe + get_status. Never mutates the workflow."""
    row = dict(task or {})
    tid = str(task_id or row.get("task_id") or "").strip()
    wf = workflow_id_for_task(row, task_id=tid)
    base = {
        "ok": False,
        "checked": False,
        "is_running": False,
        "task_id": tid,
        "workflow_id": wf,
        "status": "",
        "phase": "",
        "last_heartbeat": {},
        "cursor_handoff": {},
    }
    if not wf:
        return {**base, "error": "workflow_id_required"}
    if query_fn is None and os.getenv("PYTEST_CURRENT_TEST"):
        return {**base, "reason": "pytest_stub"}

    inspect: dict[str, Any] = {}
    if inspect_fn is not None:
        inspect = dict(inspect_fn(wf) or {})
    else:
        try:
            from inneros_core_runtime.ops_task_recovery import _inspect_temporal_workflow

            inspect = dict(_inspect_temporal_workflow(wf) or {})
        except Exception as exc:
            return {**base, "error": str(exc)[:300]}

    is_running = bool(inspect.get("is_running"))
    out = {
        **base,
        "ok": True,
        "checked": bool(inspect.get("checked", True)),
        "is_running": is_running,
        "inspect_status": str(inspect.get("status_name") or ""),
        "run_id": inspect.get("run_id"),
        "error": inspect.get("error"),
    }
    if inspect.get("exists") is False:
        return {**out, "checked": True, "reason": "workflow_not_found"}
    if not is_running:
        return out

    payload: Any = None
    try:
        if query_fn is not None:
            payload = query_fn(wf)
        else:
            payload = _query_get_status(wf)
    except Exception as exc:
        return {**out, "error": str(exc)[:300], "reason": "query_failed"}

    if isinstance(payload, dict):
        hb = payload.get("last_heartbeat") if isinstance(payload.get("last_heartbeat"), dict) else {}
        handoff = payload.get("cursor_handoff") if isinstance(payload.get("cursor_handoff"), dict) else {}
        out.update(
            {
                "status": str(payload.get("status") or ""),
                "phase": str(payload.get("phase") or ""),
                "last_heartbeat": hb,
                "cursor_handoff": handoff,
                "cursor_completion_submitted": bool(payload.get("cursor_completion_submitted")),
                "query": payload,
            }
        )
    return out


def _query_get_status(workflow_id: str) -> dict[str, Any]:
    import asyncio

    from temporalio.client import Client

    addr = (
        os.getenv("INNEROS_TEMPORAL_ADDRESS")
        or os.getenv("TEMPORAL_ADDRESS")
        or os.getenv("TEMPORAL_HOST")
        or "127.0.0.1:7233"
    )
    ns = os.getenv("INNEROS_TEMPORAL_NAMESPACE") or os.getenv("TEMPORAL_NAMESPACE") or "default"

    async def _run() -> dict[str, Any]:
        client = await Client.connect(addr, namespace=ns)
        handle = client.get_workflow_handle(workflow_id)
        result = await handle.query("get_status")
        return result if isinstance(result, dict) else {"raw": result}

    try:
        asyncio.get_running_loop()
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(lambda: asyncio.run(_run())).result(timeout=10)
    except RuntimeError:
        return asyncio.run(_run())


def _handoff_from_task(task: dict[str, Any], auth: dict[str, Any]) -> dict[str, Any]:
    for candidate in (
        auth.get("cursor_handoff"),
        (task.get("evidence") or {}).get("cursor_handoff") if isinstance(task.get("evidence"), dict) else None,
        (task.get("current_execution_state") or {}).get("cursor_handoff")
        if isinstance(task.get("current_execution_state"), dict)
        else None,
    ):
        if isinstance(candidate, dict) and str(candidate.get("claim_token") or "").strip():
            return dict(candidate)
    return {}


def reconcile_mongo_to_temporal_authority(
    *,
    limit: int = 25,
    dry_run: bool = False,
    authority_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """If Temporal still holds the claim, put Mongo back on claimed (restore token)."""
    db = mongo_store.get_db()
    actions: list[dict[str, Any]] = []
    filt = {
        "status": {
            "$in": [
                "awaiting_cursor_claim",
                "awaiting_codex_claim",
                "awaiting_antigravity_claim",
                "awaiting_gemini_claim",
                "awaiting_chatgpt_claim",
                "awaiting_meta_claim",
                "awaiting_kiro_claim",
                "awaiting_ide_claim",
                "claimed",
                "in_progress",
            ]
        },
        "workflow_id": {"$nin": [None, ""]},
    }
    rows = list(db[OPS_TASKS_COL].find(filt, {"_id": 0}).sort("updated_at", -1).limit(max(5, min(limit, 80))))
    now = _now_iso()
    for task in rows:
        if len(actions) >= limit:
            break
        tid = str(task.get("task_id") or "")
        if not tid:
            continue
        mongo_status = str(task.get("status") or "").lower()
        if task.get("execution_stop"):
            actions.append({"task_id": tid, "action": "skip_execution_stop", "mongo_status": mongo_status})
            continue
        auth = (
            dict(authority_fn(task) or {})
            if authority_fn is not None
            else query_workflow_authority(task)
        )
        holds = temporal_holds_interactive_claim(auth)
        if not holds:
            actions.append(
                {
                    "task_id": tid,
                    "action": "temporal_waiting_or_unchecked",
                    "mongo_status": mongo_status,
                    "temporal_status": auth.get("status"),
                    "temporal_phase": auth.get("phase"),
                }
            )
            continue
        if mongo_status in LIVE_CLAIM_STATUSES and str(task.get("claim_token") or "").strip():
            actions.append({"task_id": tid, "action": "already_aligned", "mongo_status": mongo_status})
            continue
        handoff = _handoff_from_task(task, auth)
        token = str(handoff.get("claim_token") or task.get("claim_token") or "").strip()
        if not token:
            actions.append({"task_id": tid, "action": "cannot_restore_missing_token", "mongo_status": mongo_status})
            continue
        lease_until = (_now() + timedelta(seconds=3600)).isoformat()
        patch = {
            "status": "claimed",
            "claim_token": token,
            "claimed_by": str(
                handoff.get("preferred_provider")
                or task.get("claimed_by")
                or task.get("assignee")
                or ""
            ),
            "worktree": str(handoff.get("worktree") or task.get("worktree") or ""),
            "lease_until": lease_until,
            "updated_at": now,
            "updated_by": "ops_temporal_authority",
            "temporal_authority_restored_at": now,
            "claim_error": "",
        }
        if dry_run:
            actions.append({"task_id": tid, "action": "would_restore_claimed", "patch": patch})
            continue
        res = db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "revision": task.get("revision")},
            {
                "$set": patch,
                "$unset": {"claim_error_detail": ""},
                "$inc": {"revision": 1},
            },
        )
        if getattr(res, "matched_count", 0) == 0:
            actions.append({"task_id": tid, "action": "cas_lost"})
            continue
        actions.append({"task_id": tid, "action": "restored_claimed", "from": mongo_status})
    return {
        "ok": True,
        "dry_run": dry_run,
        "actions": actions,
        "scanned": len(rows),
        "at": now,
        "awaiting_status_sample": awaiting_claim_status_for_task(rows[0]) if rows else "",
    }


def push_stale_mongo_claims_to_temporal(
    *,
    limit: int = 25,
    dry_run: bool = False,
    authority_fn: Callable[..., Any] | None = None,
    signal_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """ChatGPT canary: Mongo claimed/verification with a token, Temporal still awaiting handoff.

    Intel headless completed ops_78d6a80fca99 in Mongo while Temporal never got
    cursor_claim_handoff, so AG-62/gate never started. Push the token; do not
    rewrite Mongo verification back to claimed.
    """
    db = mongo_store.get_db()
    actions: list[dict[str, Any]] = []
    filt = {
        "status": {
            "$in": [
                "awaiting_cursor_claim",
                "awaiting_codex_claim",
                "awaiting_antigravity_claim",
                "awaiting_gemini_claim",
                "awaiting_chatgpt_claim",
                "awaiting_meta_claim",
                "awaiting_kiro_claim",
                "awaiting_ide_claim",
                "claimed",
                "in_progress",
                "running",
                "verification",
                "changes_required",
            ]
        },
        "claim_token": {"$nin": [None, ""]},
        "workflow_id": {"$nin": [None, ""]},
    }
    rows = list(db[OPS_TASKS_COL].find(filt, {"_id": 0}).sort("updated_at", -1).limit(max(5, min(limit, 80))))
    now = _now_iso()
    for task in rows:
        if len(actions) >= limit:
            break
        tid = str(task.get("task_id") or "")
        token = str(task.get("claim_token") or "").strip()
        if not tid or not token:
            continue
        if task.get("execution_stop"):
            continue
        auth = (
            dict(authority_fn(task) or {})
            if authority_fn is not None
            else query_workflow_authority(task)
        )
        if not temporal_awaiting_interactive_claim(auth):
            continue
        if dry_run:
            actions.append(
                {
                    "task_id": tid,
                    "action": "would_push_claim_handoff",
                    "mongo_status": task.get("status"),
                    "temporal_status": auth.get("status"),
                    "temporal_phase": auth.get("phase"),
                    "completion_submitted": bool(auth.get("cursor_completion_submitted")),
                }
            )
            continue
        signaled = ensure_temporal_has_claim_token(task, claim_token=token, signal_fn=signal_fn)
        actions.append(
            {
                "task_id": tid,
                "action": "pushed_claim_handoff" if signaled.get("ok") else "push_claim_handoff_failed",
                "mongo_status": task.get("status"),
                "temporal_status": auth.get("status"),
                "ok": bool(signaled.get("ok")),
                "error": signaled.get("error"),
                "at": now,
            }
        )
    return {"ok": True, "dry_run": dry_run, "actions": actions, "scanned": len(rows), "at": now}
