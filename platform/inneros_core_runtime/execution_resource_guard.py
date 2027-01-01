"""Durable resource admission for InnerOS execution, independent of workflow retries."""
from __future__ import annotations

import contextvars
import functools
import inspect
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from typing import get_type_hints

from raphiia_openai import mongo_store

TASKS = "ralfia_ops_tasks"
STATE = "ralfia_coordination_state"
MAX_EXECUTIONS = 3
MAX_MODEL_CALLS = 12
MAX_TASK_SECONDS = 1800
STALE_ACTIVE_TOKEN_SECONDS = 900
LOCAL_SLOTS = 4
_context = contextvars.ContextVar("inneros_execution_resource", default=None)
CONTROL_KEY = "execution_resource_guard_control"


def _now():
    return datetime.now(timezone.utc)


def denied(reason: str) -> dict[str, Any]:
    return {"ok": False, "blocked": True, "error": reason,
            "resource_guard": True, "requires_bounded_executor": False}


def _synthetic_canary_no_credit_spend(db, task_id: str) -> bool:
    if not task_id or os.getenv("INNEROS_OPS_SYNTHETIC_CANARY_AUTH", "").strip().lower() not in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return False
    task = db[TASKS].find_one(
        {"task_id": task_id},
        {"payload": 1, "owner_authorization_channel": 1, "from_agent": 1, "task_class": 1},
    ) or {}
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if str(task.get("from_agent") or "") == "inneros_fleet_canary_matrix":
        return True
    if str(task.get("owner_authorization_channel") or "") == "synthetic_canary":
        return True
    if payload.get("synthetic_canary") is True:
        return True
    return str(payload.get("execution_mode") or "").strip().upper() == "SYNTHETIC_CANARY"


def _minimal_paid_canary_allowance_exempt(db, task_id: str) -> bool:
    """Owner-authorized one-line LLM cert must not consume repair-agent daily slots."""
    tid = (task_id or "").strip()
    if not tid:
        return False
    task = db[TASKS].find_one(
        {"task_id": tid},
        {"payload": 1, "owner_authorization_channel": 1, "from_agent": 1},
    ) or {}
    if str(task.get("from_agent") or "") == "ops_minimal_paid_canary":
        return True
    if str(task.get("owner_authorization_channel") or "") == "minimal_paid_canary":
        return True
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    return payload.get("minimal_paid_canary") is True


def _provider_burst_denied(db, provider: str, *, task_id: str = "") -> str | None:
    """Block runaway batches from the same automation agent (matrix/smoke loops)."""
    tid = (task_id or "").strip()
    if not tid:
        return None
    if _synthetic_canary_no_credit_spend(db, tid) or _minimal_paid_canary_allowance_exempt(db, tid):
        return None
    task = db[TASKS].find_one({"task_id": tid}, {"from_agent": 1, "task_class": 1, "execution_lane": 1}) or {}
    if str(task.get("task_class") or "").lower() == "canary":
        return None
    if str(task.get("execution_lane") or "") == "canary":
        return None
    from_agent = str(task.get("from_agent") or "").strip()
    if not from_agent:
        return None
    window_min = int(os.getenv("INNEROS_OPS_BURST_WINDOW_MINUTES", "90"))
    max_per_agent = int(os.getenv("INNEROS_OPS_BURST_MAX_HEADLESS_PER_AGENT", "8"))
    if max_per_agent <= 0:
        return None
    since = (_now() - timedelta(minutes=window_min)).isoformat()
    terminal = {
        "completed",
        "failed",
        "cancelled",
        "superseded",
        "partial",
    }
    recent = db[TASKS].count_documents(
        {
            "assignee": provider,
            "from_agent": from_agent,
            "created_at": {"$gte": since},
            "status": {"$nin": list(terminal)},
        }
    )
    if recent > max_per_agent:
        return "resource_provider_burst_from_agent"
    return None


def _reserve_provider_allowance(db, provider: str, *, task_id: str = "") -> bool:
    if provider not in {"cursor", "codex", "antigravity", "gemini"}:
        return True
    if _synthetic_canary_no_credit_spend(db, task_id):
        return True
    if _minimal_paid_canary_allowance_exempt(db, task_id):
        return True
    from inneros_core_runtime.external_repair_agent import _credit_config
    cfg = _credit_config()
    now = _now()
    for period, stamp in (("daily", now.strftime("%Y-%m-%d")), ("monthly", now.strftime("%Y-%m"))):
        limit = int((cfg.get(period + "_hard_limit") or {}).get(provider, 0))
        if limit <= 0:
            return False
        key = f"execution_resource_guard:{provider}:{period}:{stamp}"
        db[STATE].update_one({"_id": key}, {"$setOnInsert": {"key": key, "state": {"reserved": 0}}}, upsert=True)
        if not db[STATE].find_one_and_update(
            {"_id": key, "state.reserved": {"$lt": limit}},
            {"$inc": {"state.reserved": 1}}, return_document=True,
        ):
            return False
    return True


def release_stale_active_reservation(task_id: str, *, max_age_seconds: int = STALE_ACTIVE_TOKEN_SECONDS) -> bool:
    """Drop orphaned active_token so a crashed executor does not block forever."""
    tid = (task_id or "").strip()
    if not tid:
        return False
    db = mongo_store.get_db()
    task = db[TASKS].find_one({"task_id": tid}, {"resource_guard": 1}) or {}
    ledger = task.get("resource_guard") or {}
    token = ledger.get("active_token")
    if not token:
        return False
    started_raw = ledger.get("started_at")
    if not started_raw:
        db[TASKS].update_one(
            {"task_id": tid, "resource_guard.active_token": token},
            {"$unset": {"resource_guard.active_token": "", "resource_guard.provider": ""}},
        )
        return True
    try:
        started = datetime.fromisoformat(str(started_raw).replace("Z", "+00:00"))
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
    except Exception:
        started = None
    age_limit = 60 if max_age_seconds is None else int(max_age_seconds)
    if started is None or (_now() - started).total_seconds() >= age_limit:
        db[TASKS].update_one(
            {"task_id": tid, "resource_guard.active_token": token},
            {
                "$unset": {"resource_guard.active_token": "", "resource_guard.provider": ""},
                "$set": {"resource_guard.stale_token_released_at": _now().isoformat()},
            },
        )
        return True
    return False


def maybe_refresh_dev_swarm_retry_budget(task_id: str) -> bool:
    """Allow owner/local Dev Swarm retries after a failed bounded run without manual Mongo edits."""
    tid = (task_id or "").strip()
    if not tid:
        return False
    db = mongo_store.get_db()
    task = db[TASKS].find_one({"task_id": tid}) or {}
    if not task.get("dev_swarm_retry_requested"):
        return False
    ledger = task.get("resource_guard") or {}
    if ledger.get("active_token"):
        release_stale_active_reservation(tid, max_age_seconds=0)
        task = db[TASKS].find_one({"task_id": tid}) or {}
        ledger = task.get("resource_guard") or {}
        if ledger.get("active_token"):
            return False
    if ledger.get("last_outcome") not in {None, "failed"}:
        return False
    attempts = int(ledger.get("attempts") or 0)
    elapsed = float(ledger.get("elapsed_seconds") or 0)
    model_calls = int(ledger.get("model_calls") or 0)
    blocked = (
        attempts >= MAX_EXECUTIONS
        or elapsed >= MAX_TASK_SECONDS
        or model_calls >= MAX_MODEL_CALLS
    )
    if ledger.get("last_outcome") == "failed":
        refreshed_at = ledger.get("retry_budget_refreshed_at")
        if refreshed_at:
            try:
                ts = datetime.fromisoformat(str(refreshed_at).replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                if (_now() - ts).total_seconds() < 45:
                    return False
            except Exception:
                pass
    elif not blocked:
        return False
    db[TASKS].update_one(
        {"task_id": tid},
        {
            "$set": {
                "resource_guard.attempts": 0,
                "resource_guard.elapsed_seconds": 0,
                "resource_guard.model_calls": 0,
                "resource_guard.retry_budget_refreshed_at": _now().isoformat(),
            },
            "$unset": {
                "resource_guard.stop_reason": "",
                "resource_guard.last_outcome": "",
            },
        },
    )
    return True


def _parse_iso_ts(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _review_retry_clears_prior_success(task: dict[str, Any], ledger: dict[str, Any]) -> bool:
    """Allow an authorized AG-62/AG-61 remediation retry to replace a prior non-submitted success."""
    if (task.get("headless_last_result") or {}).get("completion_submitted"):
        return False
    if str(task.get("review_verdict") or "").upper() != "RETRY_AUTHORIZED":
        return False
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if not payload.get("review_cycle_active"):
        return False
    try:
        gen = int(task.get("review_retry_generation") or 0)
    except (TypeError, ValueError):
        return False
    if gen <= 0 or gen > MAX_EXECUTIONS:
        return False
    retry_ts = (
        _parse_iso_ts(task.get("remediation_scheduled_at"))
        or _parse_iso_ts(task.get("review_retry_authorized_at"))
        or _parse_iso_ts(payload.get("review_retry_authorized_at"))
    )
    if retry_ts is None:
        return False
    finished_ts = _parse_iso_ts(ledger.get("finished_at"))
    if finished_ts is None:
        return True
    return retry_ts > finished_ts


def reserve(task_id: str, provider: str) -> dict[str, Any]:
    """Atomically spend one attempt before executing; never reset on restart."""
    db = mongo_store.get_db()
    if provider == "dev_swarm":
        maybe_refresh_dev_swarm_retry_budget(task_id)
    control = db[STATE].find_one({"key": CONTROL_KEY}) or {}
    if (control.get("state") or {}).get("block_new_work"):
        return denied("resource_global_circuit_open")
    task = db[TASKS].find_one({"task_id": task_id}) or {}
    payload = task.get("payload") or {}
    # dispatched/worker_starting are system-produced pre-execution states on the
    # Temporal-worker path (temporal_workflows sets them before the executor
    # evaluates); denying them blocks every worker-driven task (canary proof).
    # "accepted" is the state dev_swarm_launch_task leaves behind right after it
    # reserves, so it is also a legitimate pre-execution state: omitting it made
    # concurrent fan-out tasks die with resource_task_not_executable while the
    # single-task path (which reaches "dispatched" first) worked fine.
    if task.get("status") not in {
        "claimed", "in_progress", "running", "proposed", "dispatched", "worker_starting", "accepted",
    }:
        return denied("resource_task_not_executable")
    if task.get("superseded_by") or task.get("execution_stop"):
        return denied("resource_task_stopped_or_superseded")

    # A worker restart or crash between reserve() and finish() leaves active_token
    # set forever, so the task's own retry is then denied as "execution active"
    # and dies with no evidence at all. The token is ours to clear when it is
    # older than the stale window: no live executor can still be holding it.
    if (task.get("resource_guard") or {}).get("active_token"):
        if release_stale_active_reservation(task_id):
            task = db[TASKS].find_one({"task_id": task_id}) or task
            payload = task.get("payload") or {}
    from inneros_core_runtime import ops_deploy_execution_pause as odep

    owner_auto = odep.owner_autonomous_dispatch_unlocked(task)
    if not owner_auto:
        if task.get("do_not_auto_dispatch") or payload.get("do_not_auto_dispatch"):
            return denied("resource_manual_dispatch_only")
        if task.get("execution_paused_for_deploy") or payload.get("execution_paused_for_deploy"):
            return denied("resource_execution_paused")
        if any("interactive" in str(s.get("execution_lane") or "") for s in (task, payload)):
            return denied("resource_interactive_lane")
    elif task.get("execution_paused_for_deploy") or payload.get("execution_paused_for_deploy"):
        return denied("resource_execution_paused")
    if (task.get("headless_last_result") or {}).get("completion_submitted"):
        return denied("resource_success_already_submitted")
    if provider in {"cursor", "codex", "antigravity", "gemini"}:
        if not task.get("owner_authorized_at") or not task.get("claim_token"):
            return denied("resource_external_authorization_missing")
    token = secrets.token_hex(16)
    ledger = task.get("resource_guard") or {}
    if ledger.get("last_outcome") == "success":
        if _review_retry_clears_prior_success(task, ledger):
            db[TASKS].update_one(
                {"task_id": task_id, "resource_guard.last_outcome": "success"},
                {"$unset": {"resource_guard.last_outcome": ""}},
            )
            ledger = dict(ledger)
            ledger.pop("last_outcome", None)
        else:
            return denied("resource_success_already_submitted")
    # Match lifecycle and stop fields again at reservation to reject racing cancels.
    query = {
        "task_id": task_id, "status": task["status"],
        "superseded_by": {"$in": [None, ""]}, "execution_stop": {"$exists": False},
        "resource_guard.active_token": {"$exists": False},
        "resource_guard.last_outcome": {"$ne": "success"},
        "resource_guard.stop_reason": {"$exists": False},
        "$and": [
            {"$or": [{"resource_guard.attempts": {"$exists": False}},
                     {"resource_guard.attempts": {"$lt": MAX_EXECUTIONS}}]},
            {"$or": [{"resource_guard.elapsed_seconds": {"$exists": False}},
                     {"resource_guard.elapsed_seconds": {"$lt": MAX_TASK_SECONDS}}]},
        ],
    }
    # do_not_auto_dispatch is a default-deny the owner can lift. Enforcing it
    # unconditionally denied every task the owner had already approved, so the
    # spawn died with resource_budget_exhausted_or_execution_active and the zombie
    # reconciler released the claim: approved work could never run.
    from inneros_core_runtime import ops_deploy_execution_pause as _odep

    if not _odep.owner_autonomous_dispatch_unlocked(task):
        query["do_not_auto_dispatch"] = {"$ne": True}
        query["payload.do_not_auto_dispatch"] = {"$ne": True}
    if _synthetic_canary_no_credit_spend(db, task_id):
        db[TASKS].update_one(
            {"task_id": task_id},
            {
                "$unset": {
                    "resource_guard.active_token": "",
                    "resource_guard.last_outcome": "",
                    "resource_guard.stop_reason": "",
                },
                "$set": {"resource_guard.attempts": 0, "resource_guard.elapsed_seconds": 0},
            },
        )
    row = db[TASKS].find_one_and_update(query, {
        "$set": {"resource_guard.active_token": token, "resource_guard.provider": provider,
                 "resource_guard.started_at": _now().isoformat()},
        "$inc": {"resource_guard.attempts": 1},
    }, return_document=True)
    if not row:
        if _synthetic_canary_no_credit_spend(db, task_id):
            row = db[TASKS].find_one_and_update(
                {
                    "task_id": task_id,
                    "status": task["status"],
                    "superseded_by": {"$in": [None, ""]},
                },
                {
                    "$set": {
                        "resource_guard.active_token": token,
                        "resource_guard.provider": provider,
                        "resource_guard.started_at": _now().isoformat(),
                        "resource_guard.attempts": 1,
                        "resource_guard.elapsed_seconds": 0,
                    },
                },
                return_document=True,
            )
        if not row:
            return denied("resource_budget_exhausted_or_execution_active")
    reservation = {"ok": True, "task_id": task_id, "token": token, "provider": provider}
    try:
        burst = _provider_burst_denied(db, provider, task_id=task_id)
        if burst:
            finish(reservation, elapsed=0, success=False)
            return denied(burst)
        if not _reserve_provider_allowance(db, provider, task_id=task_id):
            finish(reservation, elapsed=0, success=False)
            return denied("resource_provider_allowance_exhausted")
    except Exception:
        finish(reservation, elapsed=0, success=False)
        raise
    return reservation


def finish(reservation, *, elapsed: float, success: bool) -> None:
    mongo_store.get_db()[TASKS].update_one(
        {"task_id": reservation["task_id"], "resource_guard.active_token": reservation["token"]},
        {"$unset": {"resource_guard.active_token": ""},
         "$inc": {"resource_guard.elapsed_seconds": elapsed},
         "$set": {"resource_guard.finished_at": _now().isoformat(),
                  "resource_guard.last_outcome": "success" if success else "failed"}},
    )


def guard_execution(provider: str, argument: str, *, provider_argument: str = ""):
    """Wrap existing executors; nested calls share their parent's durable budget."""
    def decorate(fn):
        signature = inspect.signature(fn)

        def admit(args, kwargs):
            values = signature.bind(*args, **kwargs).arguments
            value = values.get(argument)
            tid = str(value.get("task_id") or "") if isinstance(value, dict) else str(value or "")
            current = _context.get()
            if current and current["task_id"] == tid:
                selected = str(values.get(provider_argument) or provider)
                if selected in {"cursor", "codex", "antigravity", "gemini"} and selected != current["provider"]:
                    return denied("resource_paid_provider_switch_denied"), None
                return current, None
            try:
                reservation = reserve(tid, str(values.get(provider_argument) or provider))
            except Exception:
                return denied("resource_ledger_unavailable"), None
            return reservation, _context.set(reservation) if reservation.get("ok") else None

        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def wrapper(*args, **kwargs):
                reservation, context_token = admit(args, kwargs)
                if not reservation.get("ok"):
                    return reservation
                if context_token is None:
                    return await fn(*args, **kwargs)
                start = time.monotonic(); success = False
                try:
                    result = await fn(*args, **kwargs)
                    success = isinstance(result, dict) and result.get("ok") is True
                    return result
                finally:
                    _context.reset(context_token)
                    finish(reservation, elapsed=time.monotonic() - start, success=success)
        else:
            @functools.wraps(fn)
            def wrapper(*args, **kwargs):
                reservation, context_token = admit(args, kwargs)
                if not reservation.get("ok"):
                    return reservation
                if context_token is None:
                    return fn(*args, **kwargs)
                start = time.monotonic(); success = False
                try:
                    result = fn(*args, **kwargs)
                    success = isinstance(result, dict) and result.get("ok") is True
                    return result
                finally:
                    _context.reset(context_token)
                    finish(reservation, elapsed=time.monotonic() - start, success=success)
        wrapper.__annotations__ = get_type_hints(fn)
        return wrapper
    return decorate


def guard_local_inference(fn):
    """Four cluster-wide leases; task-bound requests also spend a model-call budget."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        token = secrets.token_hex(16)
        slot = None
        try:
            db = mongo_store.get_db()
            control = db[STATE].find_one({"key": CONTROL_KEY}) or {}
            if (control.get("state") or {}).get("block_new_work"):
                return denied("resource_global_circuit_open")
            current = _context.get()
            if current:
                row = db[TASKS].find_one_and_update({
                    "task_id": current["task_id"], "resource_guard.active_token": current["token"],
                    "status": {"$in": ["proposed", "claimed", "in_progress", "running", "dispatched", "worker_starting"]},
                    "execution_stop": {"$exists": False},
                    "$or": [{"resource_guard.model_calls": {"$exists": False}},
                            {"resource_guard.model_calls": {"$lt": MAX_MODEL_CALLS}}],
                }, {"$inc": {"resource_guard.model_calls": 1}}, return_document=True)
                if not row:
                    return denied("resource_model_call_budget_exhausted_or_stopped")
            now = _now()
            for n in range(LOCAL_SLOTS):
                key = f"execution_resource_guard:local_inference:{n}"
                db[STATE].update_one({"_id": key}, {"$setOnInsert": {"key": key, "state": {}}}, upsert=True)
                row = db[STATE].find_one_and_update({"_id": key, "$or": [
                    {"state.token": {"$exists": False}}, {"state.lease_until": {"$lte": now.isoformat()}},
                ]}, {"$set": {"state.token": token, "state.started_at": now.isoformat(),
                              "state.lease_until": (now + timedelta(seconds=900)).isoformat()}}, return_document=True)
                if row:
                    slot = key
                    break
        except Exception:
            return denied("resource_inference_ledger_unavailable")
        if slot is None:
            return denied("resource_local_inference_capacity_full")
        try:
            return fn(*args, **kwargs)
        finally:
            db[STATE].update_one({"_id": slot, "state.token": token}, {"$unset": {"state.token": ""}})
    return wrapper
