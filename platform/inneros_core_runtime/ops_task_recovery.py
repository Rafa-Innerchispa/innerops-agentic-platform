"""Targeted single-task OPS recovery engine (coordination.ops.recover_task.v1).

Recovers ONE orphaned/dead-workflow OPS task via canonical transition with:
- optimistic concurrency guard (expected_revision),
- preflight inspection (Mongo state, Temporal workflow status, active leases/locks, repo policy),
- dry-run simulation mode (default True),
- idempotency replay protection,
- per-task server-side coordination lock,
- immutable audit trail (no global reset, no admin escalation, no false completion).
"""

from __future__ import annotations

import asyncio
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from inneros_core_runtime import ops_worktree_policy as owp

OPS_TASKS_COL = "ralfia_ops_tasks"
RECOVERY_AUDIT_COL = "ralfia_ops_recovery_audit"
LOCKS_COL = "ralfia_coordination_locks"
LEASES_COL = "ralfia_task_leases"

TERMINAL_STATUSES = frozenset({"completed", "done", "cancelled", "canceled"})
RECOVERABLE_ORPHAN_STATUSES = frozenset(
    {
        "worker_starting",
        "hydrating",
        "dispatched",
        "failed",
        "blocked",
        "blocked_with_cause",
        "pending_human_review",
        "queued",
        "in_progress",
        "running",
        "waiting_for_binding",
        "awaiting_cursor_claim",
    }
)

# Mongo already parked on binding/block while Temporal still shows RUNNING (no active lease).
_STALE_TEMPORAL_MONGO_STATUSES = frozenset(
    {
        "blocked",
        "blocked_with_cause",
        "waiting_for_binding",
        "awaiting_cursor_claim",
        "failed",
    }
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_db():
    from inneros_core_runtime import mongo_store

    return mongo_store.get_db()


def _inspect_temporal_workflow(workflow_id: str) -> dict[str, Any]:
    """Read-only Temporal status check. Safe offline/during pytest."""
    if os.getenv("PYTEST_CURRENT_TEST"):
        return {
            "checked": False,
            "status_name": "UNKNOWN_PYTEST",
            "is_running": False,
            "workflow_id": workflow_id,
        }
    try:
        from temporalio.client import Client, WorkflowExecutionStatus

        addr = os.getenv("TEMPORAL_ADDRESS") or os.getenv("TEMPORAL_HOST") or "127.0.0.1:7233"
        ns = os.getenv("INNEROS_TEMPORAL_NAMESPACE") or os.getenv("TEMPORAL_NAMESPACE") or "default"

        async def _probe() -> dict[str, Any]:
            client = await Client.connect(addr, namespace=ns)
            h = client.get_workflow_handle(workflow_id)
            try:
                desc = await h.describe()
            except Exception as exc:
                msg = str(exc)
                if "not found" in msg.lower():
                    return {
                        "checked": True,
                        "exists": False,
                        "status_name": "NOT_FOUND",
                        "is_running": False,
                        "workflow_id": workflow_id,
                    }
                return {
                    "checked": False,
                    "error": msg[:300],
                    "status_name": "PROBE_ERROR",
                    "is_running": False,
                    "workflow_id": workflow_id,
                }
            st = desc.status
            name = st.name if hasattr(st, "name") else str(st)
            is_running = st == WorkflowExecutionStatus.RUNNING
            return {
                "checked": True,
                "exists": True,
                "status_name": name,
                "is_running": is_running,
                "workflow_id": workflow_id,
                "run_id": desc.run_id,
                "task_queue": desc.task_queue,
                "start_time": desc.start_time.isoformat() if desc.start_time else None,
                "close_time": desc.close_time.isoformat() if desc.close_time else None,
            }

        try:
            asyncio.get_running_loop()
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(lambda: asyncio.run(_probe())).result(timeout=10)
        except RuntimeError:
            return asyncio.run(_probe())
    except Exception as exc:
        return {
            "checked": False,
            "error": str(exc)[:300],
            "status_name": "UNAVAILABLE",
            "is_running": False,
            "workflow_id": workflow_id,
        }


def _is_stale_running_temporal_shell(
    task: dict[str, Any],
    temporal_info: dict[str, Any],
    active_lease: dict[str, Any] | None,
) -> bool:
    if not temporal_info.get("is_running"):
        return False
    if active_lease:
        return False
    status = str(task.get("status") or "").strip().lower()
    if status in _STALE_TEMPORAL_MONGO_STATUSES:
        return True
    if status == "blocked" and str(task.get("claim_error") or "").strip():
        return True
    return False


def _terminate_temporal_workflow(workflow_id: str, run_id: str | None, *, reason: str) -> dict[str, Any]:
    if os.getenv("PYTEST_CURRENT_TEST"):
        return {"ok": True, "skipped": "pytest", "workflow_id": workflow_id}
    try:
        from temporalio.client import Client

        addr = os.getenv("TEMPORAL_ADDRESS") or os.getenv("TEMPORAL_HOST") or "127.0.0.1:7233"
        ns = os.getenv("INNEROS_TEMPORAL_NAMESPACE") or os.getenv("TEMPORAL_NAMESPACE") or "default"

        async def _term() -> dict[str, Any]:
            client = await Client.connect(addr, namespace=ns)
            handle = (
                client.get_workflow_handle(workflow_id, run_id=run_id)
                if run_id
                else client.get_workflow_handle(workflow_id)
            )
            await handle.terminate(reason=reason[:200])
            return {"ok": True, "workflow_id": workflow_id, "run_id": run_id, "terminated": True}

        try:
            asyncio.get_running_loop()
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(lambda: asyncio.run(_term())).result(timeout=15)
        except RuntimeError:
            return asyncio.run(_term())
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:300], "workflow_id": workflow_id}


def _active_lease_info(db: Any, task_id: str) -> dict[str, Any] | None:
    now_iso = _now_iso()
    try:
        lease = db[LEASES_COL].find_one(
            {"task_id": task_id, "status": "active", "expires_at": {"$gt": now_iso}},
            {"_id": 0},
        )
        return lease
    except Exception:
        return None


def _validate_repo_candidate(repo: str) -> dict[str, Any]:
    cleaned = (repo or "").strip()
    if not cleaned:
        return {"ok": True, "repo": "", "valid": True, "reason": "empty_or_cleared"}
    if owp.is_false_repo_slug(cleaned):
        return {
            "ok": False,
            "repo": cleaned,
            "valid": False,
            "error": "FALSE_REPO_SLUG",
            "message": f"Repo '{cleaned}' is a non-GitHub prose/lane slug and cannot be hydrated.",
        }
    try:
        from inneros_core_runtime import local_execution_plane as lep

        pol = lep.repo_policy_status()
        allowed = set(pol.get("repos") or [])
        if allowed and cleaned not in allowed:
            # Also check short name match (e.g. innerops-agentic-platform -> Rafa-Innerchispa/innerops-agentic-platform)
            matches = [r for r in allowed if r.endswith(f"/{cleaned}")]
            if len(matches) == 1:
                return {"ok": True, "repo": matches[0], "valid": True, "normalized": True}
            return {
                "ok": False,
                "repo": cleaned,
                "valid": False,
                "error": "REPO_NOT_ALLOWLISTED",
                "message": f"Repo '{cleaned}' is not in local_execution_plane allowlist.",
            }
    except Exception:
        pass
    return {"ok": True, "repo": cleaned, "valid": True}


def _acquire_recovery_lock(db: Any, task_id: str, actor: str, ttl_seconds: int = 60) -> dict[str, Any]:
    lock_key = f"ops_recover:{task_id}"
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    expires_iso = (now + timedelta(seconds=ttl_seconds)).isoformat()
    token = f"lock_{secrets.token_hex(6)}"

    # Remove expired lock first if present
    db[LOCKS_COL].delete_many({"lock_key": lock_key, "expires_at": {"$lte": now_iso}})
    existing = db[LOCKS_COL].find_one({"lock_key": lock_key, "expires_at": {"$gt": now_iso}}, {"_id": 0})
    if existing:
        return {
            "ok": False,
            "status": 409,
            "error": "RECOVERY_LOCK_HELD",
            "lock_key": lock_key,
            "holder": existing.get("owner"),
            "expires_at": existing.get("expires_at"),
        }
    db[LOCKS_COL].insert_one(
        {
            "lock_key": lock_key,
            "task_id": task_id,
            "owner": actor,
            "token": token,
            "acquired_at": now_iso,
            "expires_at": expires_iso,
        }
    )
    return {"ok": True, "lock_key": lock_key, "token": token, "expires_at": expires_iso}


def _release_recovery_lock(db: Any, lock_key: str, token: str) -> None:
    try:
        db[LOCKS_COL].delete_one({"lock_key": lock_key, "token": token})
    except Exception:
        pass


def recover_single_ops_task(
    *,
    task_id: str,
    expected_revision: int,
    actor: str = "chatgpt",
    dry_run: bool = True,
    idempotency_key: str = "",
    repo_override: str | None = None,
    clear_invalid_repo: bool = False,
    re_dispatch: bool = True,
    reason: str = "",
    db: Any = None,
    temporal_probe_fn: Any = None,
    temporal_start_fn: Any = None,
) -> dict[str, Any]:
    """Preflight and canonically recover ONE orphaned OPS task without global resets."""
    tid = (task_id or "").strip()
    if not tid or not tid.startswith("ops_"):
        return {
            "ok": False,
            "status": 400,
            "error": "INVALID_TASK_ID",
            "message": "task_id must be a single concrete ops_<id> identifier (no wildcards/global resets).",
        }
    if expected_revision is None or not isinstance(expected_revision, int) or expected_revision < 1:
        return {
            "ok": False,
            "status": 400,
            "error": "EXPECTED_REVISION_REQUIRED",
            "message": "expected_revision (positive integer) is required for optimistic concurrency.",
        }

    idem = (idempotency_key or "").strip()
    if not dry_run and not idem:
        return {
            "ok": False,
            "status": 400,
            "error": "IDEMPOTENCY_KEY_REQUIRED",
            "message": "idempotency_key is required when dry_run=false.",
        }

    db_conn = db if db is not None else _get_db()

    # 1. Idempotency replay check (before lock or mutation)
    if idem:
        prior = db_conn[RECOVERY_AUDIT_COL].find_one(
            {"idempotency_key": idem, "task_id": tid, "dry_run": False},
            {"_id": 0},
        )
        if prior:
            return {
                "ok": True,
                "idempotent_replay": True,
                "task_id": tid,
                "audit_id": prior.get("audit_id"),
                "receipt": prior.get("receipt") or prior,
            }

    # 2. Load task & run preflight checks
    task = db_conn[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
    if not task:
        return {
            "ok": False,
            "status": 404,
            "error": "TASK_NOT_FOUND",
            "task_id": tid,
        }

    current_rev = int(task.get("revision") or 0)
    current_status = str(task.get("status") or "").strip().lower()
    workflow_id = str(task.get("workflow_id") or f"ops_task:{tid}")
    current_repo = str(task.get("repo") or "").strip()

    probe_fn = temporal_probe_fn or _inspect_temporal_workflow
    temporal_info = probe_fn(workflow_id)
    active_lease = _active_lease_info(db_conn, tid)
    stale_temporal_shell = _is_stale_running_temporal_shell(task, temporal_info, active_lease)

    # Determine target repo
    target_repo = current_repo
    repo_check = _validate_repo_candidate(current_repo)
    if repo_override is not None:
        repo_check = _validate_repo_candidate(repo_override)
        if not repo_check.get("ok"):
            return {
                "ok": False,
                "status": 400,
                "error": repo_check.get("error", "INVALID_REPO_OVERRIDE"),
                "message": repo_check.get("message"),
                "task_id": tid,
            }
        target_repo = str(repo_check.get("repo") or "")
    elif clear_invalid_repo and not repo_check.get("ok"):
        target_repo = ""
        repo_check = {"ok": True, "repo": "", "valid": True, "cleared_invalid": current_repo}

    preflight = {
        "task_id": tid,
        "current_status": current_status,
        "current_revision": current_rev,
        "expected_revision": expected_revision,
        "revision_match": current_rev == expected_revision,
        "workflow_id": workflow_id,
        "previous_run_id": task.get("run_id"),
        "temporal": temporal_info,
        "stale_temporal_shell": stale_temporal_shell,
        "active_lease": active_lease,
        "current_repo": current_repo,
        "target_repo": target_repo,
        "repo_validation": repo_check,
        "is_terminal": current_status in TERMINAL_STATUSES,
        "is_recoverable_status": current_status in RECOVERABLE_ORPHAN_STATUSES,
    }

    if current_status in TERMINAL_STATUSES:
        return {
            "ok": False,
            "status": 409,
            "error": "TASK_TERMINAL",
            "message": f"Task '{tid}' is already in terminal status '{current_status}' and cannot be recovered.",
            "preflight": preflight,
        }
    if current_rev != expected_revision:
        return {
            "ok": False,
            "status": 409,
            "error": "REVISION_MISMATCH",
            "message": f"Expected revision {expected_revision}, but task '{tid}' is at revision {current_rev}.",
            "preflight": preflight,
        }
    if temporal_info.get("is_running") and not stale_temporal_shell:
        return {
            "ok": False,
            "status": 409,
            "error": "WORKFLOW_STILL_RUNNING",
            "message": f"Temporal workflow '{workflow_id}' is still RUNNING; refusing recovery to avoid duplicate execution.",
            "preflight": preflight,
        }
    if active_lease:
        return {
            "ok": False,
            "status": 409,
            "error": "ACTIVE_LEASE_PRESENT",
            "message": f"Task '{tid}' holds an active lease owned by '{active_lease.get('owner')}'.",
            "preflight": preflight,
        }
    if not repo_check.get("ok"):
        return {
            "ok": False,
            "status": 400,
            "error": repo_check.get("error", "INVALID_CURRENT_REPO"),
            "message": (
                f"Current repo '{current_repo}' is invalid ({repo_check.get('error')}). "
                "Supply an allowlisted repo_override or set clear_invalid_repo=true."
            ),
            "preflight": preflight,
        }

    planned_transition = {
        "from_status": current_status,
        "to_status": "queued",
        "from_revision": current_rev,
        "to_revision": current_rev + 1,
        "from_repo": current_repo,
        "to_repo": target_repo or None,
        "re_dispatch_temporal": bool(re_dispatch),
        "workflow_id": workflow_id,
    }

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "task_id": tid,
            "preflight": preflight,
            "planned_transition": planned_transition,
            "message": (
                f"Dry-run preflight PASSED for {tid} (rev {current_rev} -> {current_rev + 1}). "
                "Set dry_run=false with an idempotency_key to execute canonical single-task recovery."
            ),
        }

    # 3. Acquire per-task lock & apply atomic optimistic-concurrency transition
    lock = _acquire_recovery_lock(db_conn, tid, actor=actor, ttl_seconds=60)
    if not lock.get("ok"):
        return lock

    audit_id = f"rec_{secrets.token_hex(6)}"
    now_iso = _now_iso()
    try:
        recovery_record = {
            "audit_id": audit_id,
            "recovered_at": now_iso,
            "recovered_by": actor,
            "idempotency_key": idem,
            "reason": (reason or "targeted_orphan_recovery")[:500],
            "from_status": current_status,
            "from_revision": current_rev,
            "to_revision": current_rev + 1,
            "from_repo": current_repo,
            "to_repo": target_repo or None,
            "previous_run_id": task.get("run_id"),
            "previous_temporal_status": temporal_info.get("status_name"),
        }

        updated_doc = db_conn[OPS_TASKS_COL].find_one_and_update(
            {"task_id": tid, "revision": expected_revision},
            {
                "$set": {
                    "status": "queued",
                    "repo": target_repo or None,
                    "updated_at": now_iso,
                    "updated_by": actor,
                    "last_recovery": recovery_record,
                    "evidence": {
                        "recovered_from_status": current_status,
                        "recovered_from_run_id": task.get("run_id"),
                        "recovery_audit_id": audit_id,
                        "recovered_at": now_iso,
                        "recovered_by": actor,
                    },
                    "resource_guard.attempts": 0,
                    "resource_guard.elapsed_seconds": 0,
                    "resource_guard.model_calls": 0,
                    "resource_guard.retry_budget_refreshed_at": now_iso,
                },
                "$unset": {
                    "resource_guard.active_token": "",
                    "resource_guard.stop_reason": "",
                    "resource_guard.last_outcome": "",
                },
                "$inc": {"revision": 1},
            },
            return_document=True,
        )
        if not updated_doc:
            return {
                "ok": False,
                "status": 409,
                "error": "CONCURRENT_REVISION_CONFLICT",
                "message": f"Task '{tid}' revision changed concurrently before lock update.",
                "task_id": tid,
            }
        updated_doc.pop("_id", None)

        temporal_terminate: dict[str, Any] = {"skipped": not stale_temporal_shell}
        if stale_temporal_shell:
            temporal_terminate = _terminate_temporal_workflow(
                workflow_id,
                str(task.get("run_id") or temporal_info.get("run_id") or "") or None,
                reason=f"stale_shell_recovery:{audit_id}",
            )
            if not temporal_terminate.get("ok"):
                return {
                    "ok": False,
                    "status": 409,
                    "error": "STALE_TEMPORAL_TERMINATE_FAILED",
                    "message": temporal_terminate.get("error", "terminate_failed"),
                    "preflight": preflight,
                    "temporal_terminate": temporal_terminate,
                }

        temporal_dispatch: dict[str, Any] = {"skipped": not re_dispatch}
        if re_dispatch:
            if temporal_start_fn is not None:
                temporal_dispatch = temporal_start_fn(updated_doc)
            else:
                from inneros_core_runtime import durable_coordination_spine

                temporal_dispatch = durable_coordination_spine.start_task_workflow(updated_doc)
            if temporal_dispatch.get("ok") and temporal_dispatch.get("run_id"):
                db_conn[OPS_TASKS_COL].update_one(
                    {"task_id": tid},
                    {
                        "$set": {
                            "run_id": temporal_dispatch.get("run_id"),
                            "workflow_id": temporal_dispatch.get("workflow_id") or workflow_id,
                            "updated_at": _now_iso(),
                        }
                    },
                )

        receipt = {
            "ok": True,
            "dry_run": False,
            "audit_id": audit_id,
            "task_id": tid,
            "idempotency_key": idem,
            "from_status": current_status,
            "to_status": "queued",
            "from_revision": current_rev,
            "to_revision": current_rev + 1,
            "from_repo": current_repo,
            "to_repo": target_repo or None,
            "previous_run_id": task.get("run_id"),
            "new_run_id": temporal_dispatch.get("run_id"),
            "workflow_id": temporal_dispatch.get("workflow_id") or workflow_id,
            "temporal_terminate": temporal_terminate,
            "temporal_dispatch": temporal_dispatch,
            "recovered_at": now_iso,
            "recovered_by": actor,
        }

        db_conn[RECOVERY_AUDIT_COL].insert_one(
            {
                "audit_id": audit_id,
                "task_id": tid,
                "idempotency_key": idem,
                "dry_run": False,
                "actor": actor,
                "created_at": now_iso,
                "preflight": preflight,
                "receipt": receipt,
            }
        )
        try:
            from inneros_core_runtime import mongo_store

            mongo_store.log_coordination(
                agent=actor.upper(),
                summary=(
                    f"Targeted recovery {audit_id} for {tid}: {current_status} (rev {current_rev}) -> "
                    f"queued (rev {current_rev + 1}), repo={target_repo or None}, new_run_id={temporal_dispatch.get('run_id')}"
                ),
                project="innerops-agentic-platform",
                tool_used="coordination.ops.recover_task.v1",
            )
        except Exception:
            pass
        return receipt
    finally:
        _release_recovery_lock(db_conn, lock["lock_key"], lock["token"])
