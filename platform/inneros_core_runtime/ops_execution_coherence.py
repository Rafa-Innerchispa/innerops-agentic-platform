"""Keep provider, lane, model and repo coherent so create/handoff/claim cannot stall.

The 31-Dec stalls were the same class of bug in four costumes:
- coding ops with no repo (`missing_repo_binding`) sat blocked forever
- executor handoff changed assignee but left the previous `*_interactive` lane
- preflight failures (dirty worktree, quota) counted as paid model attempts
- owner auth on an IDE lane still auto-spawned paid headless
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

INNEROS_PLATFORM_REPO = "Rafa-Innerchispa/innerops-agentic-platform"

# Failures that never reached a paid model. Do not increment bounded_model_attempts.
PREFLIGHT_NO_SPEND_ERRORS = frozenset(
    {
        "worktree_contamination_preflight_failed",
        "resource_provider_allowance_exhausted",
        "resource_budget_exhausted_or_execution_active",
        "missing_repo_binding",
        "execution_binding_unresolved",
        "bounded_runner_requires_repo",
        "interactive_handoff_required",
        "interactive_lane",
        "task_not_executable",
    }
)

# Cursor/Codex/Antigravity/Kiro "procede" means an IDE session, not HA headless.
IDE_SESSION_NO_AUTO_HEADLESS = frozenset(
    {"cursor", "codex", "antigravity", "gemini", "chatgpt", "kiro"}
)

_PLATFORM_MARKERS = (
    "inneros —",
    "inneros -",
    "inneros —",
    "mcp gateway",
    "second brain",
    "dev swarm",
    "autorizacion",
    "autorización",
    "timestamps de historial",
    "innerops-agentic-platform",
    "capability gateway",
    "coordinación",
    "coordinacion",
    "routing, autorizaciones",
    "headless, coordinación",
)

_RELATED_PLATFORM = frozenset(
    {
        "inneros",
        "innerops-agentic-platform",
        "inneros / access one / second brain",
        "inneros / access one / second brain",
    }
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def owner_timestamp(value: str | datetime | None = None) -> dict[str, str]:
    """UTC persistente + hora visible America/Guayaquil con segundos."""
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    elif value:
        text = str(value).replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except ValueError:
            dt = datetime.now(timezone.utc)
    else:
        dt = datetime.now(timezone.utc)
    gyt = dt.astimezone(ZoneInfo("America/Guayaquil"))
    return {
        "utc": dt.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "america_guayaquil": gyt.strftime("%Y-%m-%d %H:%M:%S GYT"),
    }


def interactive_claim_overrides_freeze(task: dict[str, Any]) -> bool:
    """A live IDE claim may reopen Temporal even when do_not_auto_dispatch is set.

    Headless stays frozen; only claim_token + *_interactive can complete after a
    terminal workflow (ops_2632 retry sat on 'workflow execution already completed').
    """
    token = str((task or {}).get("claim_token") or "").strip()
    if not token:
        return False
    lane = str((task or {}).get("execution_lane") or (task or {}).get("runner") or "").lower()
    return "interactive" in lane


def is_preflight_no_spend(error_code: str) -> bool:
    err = str(error_code or "").strip().lower()
    if err in PREFLIGHT_NO_SPEND_ERRORS:
        return True
    return "preflight" in err or "contamination" in err or "allowance_exhausted" in err


def interactive_lane_for(provider: str) -> str:
    from inneros_core_runtime.agent_provider_registry import normalize_provider

    key = normalize_provider(provider)
    spec_lane = ""
    try:
        from inneros_core_runtime import agent_provider_registry as apr

        spec = apr.provider_spec(key) or {}
        spec_lane = str(spec.get("default_lane") or "")
    except Exception:
        spec_lane = ""
    return spec_lane or f"{key}_interactive"


def coerce_lane_to_provider(provider: str, lane: str) -> str:
    """If an IDE provider is paired with another IDE's lane, keep the provider."""
    from inneros_core_runtime.agent_provider_registry import interactive_providers, normalize_provider

    prov = normalize_provider(provider)
    current = str(lane or "").strip().lower()
    if prov not in interactive_providers():
        return current
    expected = interactive_lane_for(prov)
    if current.endswith("_interactive") and current != expected:
        return expected
    if current in {"interactive_ide", "owner_handoff", "external_ide", "cursor_session"}:
        return expected
    return current


def infer_coordination_repo(task: dict[str, Any]) -> str | None:
    """InnerOS coordination/MCP coding without a repo binds the platform repo.

    Never invents Access One's product repo; that work stays Codex-owned.
    """
    from inneros_core_runtime.ops_create_binding_validate import canonicalize_repo_ref

    raw = str(task.get("repo") or "").strip()
    if raw:
        return canonicalize_repo_ref(raw)
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    for key in ("canonical_repo", "binding_repo"):
        hint = str(payload.get(key) or "").strip()
        if hint and "/" in hint and " " not in hint:
            return canonicalize_repo_ref(hint)
    if payload.get("avoid_active_access_one_conflicts") is True:
        return INNEROS_PLATFORM_REPO
    related = str(task.get("related_project") or task.get("project_id") or "").strip()
    if related.lower() in _RELATED_PLATFORM or related.lower().startswith("inneros /"):
        return INNEROS_PLATFORM_REPO
    blob = " ".join(
        str(task.get(k) or "")
        for k in ("title", "objective", "description", "related_project", "project_id")
    ).lower()
    if "inneros-buildings-access-one" in blob and "mcp" not in blob:
        return None
    if any(marker in blob for marker in _PLATFORM_MARKERS):
        return INNEROS_PLATFORM_REPO
    if "inneros" in blob and "mcp" in blob:
        return INNEROS_PLATFORM_REPO
    return None


def aligned_executor_fields(
    task: dict[str, Any],
    *,
    to_provider: str,
    do_not_auto_dispatch: bool = True,
) -> dict[str, Any]:
    """Mongo $set fragment: assignee, lane, model and awaiting status stay a triple."""
    from inneros_core_runtime.agent_provider_registry import normalize_provider
    from inneros_core_runtime.interactive_ops_runner import pinned_model
    from inneros_core_runtime.ops_awaiting_claim import awaiting_claim_status_for_provider

    prov = normalize_provider(to_provider)
    lane = interactive_lane_for(prov)
    # Drop the previous provider's pin. resolve_preferred_model() would otherwise
    # keep composer-2.5-fast after Cursor→Kiro (ops_eefde / exec_ef7949b9862d).
    scratch = dict(task or {})
    scratch.pop("preferred_model", None)
    scratch.pop("effective_model", None)
    pin = str(pinned_model(prov, scratch) or "").strip()
    fields: dict[str, Any] = {
        "assignee": prov,
        "assigned_to": prov,
        "preferred_provider": prov,
        "execution_lane": lane,
        "runner": lane,
        "preferred_model": pin,
        "effective_model": pin,
        "do_not_auto_dispatch": bool(do_not_auto_dispatch),
        "status": awaiting_claim_status_for_provider(prov),
        "updated_at": _now(),
    }
    payload = dict(task.get("payload") or {})
    payload["do_not_auto_dispatch"] = bool(do_not_auto_dispatch)
    payload["preferred_provider"] = prov
    payload["preferred_model"] = pin
    fields["payload"] = payload
    return fields


def reassign_waiting_executor(
    task_id: str,
    to_provider: str,
    *,
    owner_actor: str = "RAFAEL",
    reason: str = "owner_reassign_waiting",
    db: Any | None = None,
) -> dict[str, Any]:
    """Move a waiting/blocked ops to another IDE without a live claim token.

    Refuses to steal Codex Access One product work.
    """
    from raphiia_openai import mongo_store

    from inneros_core_runtime.coordination_live import OPS_TASKS_COL

    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    coll_db = db if db is not None else mongo_store.get_db()
    coll = coll_db[OPS_TASKS_COL]
    task = coll.find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": tid}
    repo = str(task.get("repo") or "").lower()
    assignee = str(task.get("assignee") or "").lower()
    if "inneros-buildings-access-one" in repo and assignee == "codex":
        return {
            "ok": False,
            "error": "access_one_codex_protected",
            "task_id": tid,
        }
    status = str(task.get("status") or "").lower()
    waiting = (
        status.startswith("awaiting_")
        or status
        in {
            "blocked",
            "changes_required",
            "queued",
            "waiting_for_binding",
            "failed",
        }
    )
    if not waiting:
        return {"ok": False, "error": "not_waiting", "status": status, "task_id": tid}
    now = _now()
    fields = aligned_executor_fields(task, to_provider=to_provider, do_not_auto_dispatch=True)
    fields.update(
        {
            "owner_authorized_at": now,
            "owner_authorized_by": owner_actor,
            "owner_authorization_channel": "owner_reassign_waiting",
            "last_handoff_at": now,
            "last_handoff_reason": (reason or "")[:240],
            "claim_error": "",
        }
    )
    audit = {
        "at": now,
        "from": str(task.get("assignee") or ""),
        "to": fields["assignee"],
        "reason": (reason or "")[:200],
        "owner_actor": owner_actor,
        "mode": "reassign_waiting",
    }
    coll.update_one(
        {"task_id": tid},
        {
            "$set": fields,
            "$unset": {
                "claim_token": "",
                "lease_until": "",
                "claimed_at": "",
                "claimed_by": "",
                "claim_host": "",
                "claim_backoff_until": "",
                "binding_blockers": "",
            },
            "$inc": {"handoff_generation": 1, "revision": 1},
            "$push": {"handoff_audit": {"$each": [audit], "$slice": -30}},
        },
    )
    return {
        "ok": True,
        "task_id": tid,
        "from_provider": str(task.get("assignee") or ""),
        "to_provider": fields["assignee"],
        "status": fields["status"],
        "execution_lane": fields["execution_lane"],
    }


# The worker's own deadline is capped at 30 minutes; past this it is not running.
_PHONE_RUN_MAX_MINUTES = 35
_PHONE_RUN_ACTIVE = frozenset({"claimed", "in_progress", "running"})
_PHONE_RUN_STOPPED = frozenset({"failed", "blocked", "partial", "queued"})


def phone_run_stopped(task: dict[str, Any], *, now: datetime | None = None) -> bool:
    """True when a phone-approved run was spent and ended without submitting work."""
    from inneros_core_runtime.ops_headless_execution_policy import owner_run_grant, owner_run_used

    if not owner_run_used(task):
        return False
    if str(task.get("headless_stop_notified_grant") or "") == owner_run_grant(task):
        return False
    if (task.get("headless_last_result") or {}).get("completion_submitted"):
        return False
    status = str(task.get("status") or "").lower()
    if status in _PHONE_RUN_STOPPED:
        return True
    if status not in _PHONE_RUN_ACTIVE and not (
        status.startswith("awaiting_") and status.endswith("_claim")
    ):
        return False
    if task.get("headless_execution_finished_at") or not task.get("headless_execution_started_at"):
        return True
    try:
        spent = datetime.fromisoformat(str(task.get("headless_grant_consumed_at")).replace("Z", "+00:00"))
    except ValueError:
        return True
    return ((now or datetime.now(timezone.utc)) - spent).total_seconds() > _PHONE_RUN_MAX_MINUTES * 60


def notify_stopped_phone_runs(*, limit: int = 20, db: Any | None = None) -> dict[str, Any]:
    """Tell the owner once per approval that the run stopped and will not retry alone.

    A sweep instead of a hook in each worker: a killed worker, a failed spawn and
    an exhausted quota never reach the worker's own notification code.
    """
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from inneros_core_runtime.notifications import inneros_owner_lifecycle as life
    from inneros_core_runtime.ops_headless_execution_policy import owner_run_grant

    if db is None:
        from raphiia_openai import mongo_store

        db = mongo_store.get_db()
    coll = db[OPS_TASKS_COL]
    rows = coll.find(
        {
            "headless_grant_consumed": {"$exists": True},
            "status": {"$nin": ["completed", "done", "cancelled", "canceled", "superseded", "archived"]},
        },
        {"_id": 0},
    ).sort("headless_grant_consumed_at", -1).limit(max(1, min(int(limit), 100)))
    notified: list[str] = []
    failed: list[str] = []
    for task in rows:
        if not phone_run_stopped(task):
            continue
        tid = str(task.get("task_id") or "")
        last = task.get("headless_last_result") or {}
        spawn = task.get("headless_spawn_last") or {}
        cause = str(last.get("error") or task.get("claim_error") or spawn.get("error") or "sin causa registrada")
        # Both nodes run this sweep: whoever takes the marker sends the notice.
        grant = owner_run_grant(task)
        mine = coll.update_one(
            {"task_id": tid, "headless_stop_notified_grant": {"$ne": grant}},
            {"$set": {"headless_stop_notified_grant": grant}},
        )
        if not mine.modified_count:
            continue
        out = life.notify_lifecycle(
            task,
            event="run_stopped",
            detail=f"Se ejecut\u00f3 una vez y se detuvo: {cause[:200]}. No se repetir\u00e1 sola; necesita tu decisi\u00f3n.",
            force=True,
        )
        if not out.get("publish_ok"):
            coll.update_one({"task_id": tid}, {"$unset": {"headless_stop_notified_grant": ""}})
            failed.append(tid)
            continue
        notified.append(tid)
    return {"ok": not failed, "notified": notified, "failed": failed}


def repair_incoherent_executors(*, limit: int = 40, db: Any | None = None) -> dict[str, Any]:
    """Fix live stalls: provider/lane mismatch and InnerOS repo inference."""
    from raphiia_openai import mongo_store

    from inneros_core_runtime.agent_provider_registry import interactive_providers, normalize_provider
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from inneros_core_runtime.ops_create_binding_validate import repair_stale_binding_validations

    coll_db = db if db is not None else mongo_store.get_db()
    coll = coll_db[OPS_TASKS_COL]
    terminal = {"completed", "cancelled", "canceled", "superseded"}
    rows = list(
        coll.find(
            {
                "status": {"$nin": sorted(terminal)},
                "$or": [
                    {"execution_lane": {"$regex": "_interactive$"}},
                    {"binding_blockers.0": {"$exists": True}},
                    {"claim_error": "execution_binding_unresolved"},
                    {"claim_error": "missing_repo_binding"},
                ],
            },
            {"_id": 0},
        ).limit(max(1, min(int(limit), 80)))
    )
    aligned: list[str] = []
    ide = interactive_providers()
    for task in rows:
        tid = str(task.get("task_id") or "").strip()
        if not tid:
            continue
        prov = normalize_provider(
            task.get("preferred_provider") or task.get("assignee") or task.get("assigned_to")
        )
        if prov not in ide:
            continue
        expected = interactive_lane_for(prov)
        lane = str(task.get("execution_lane") or "").strip().lower()
        if lane == expected:
            continue
        if not (lane.endswith("_interactive") or lane in {"interactive_ide", "owner_handoff", "external_ide", "cursor_session", ""}):
            continue
        fields = aligned_executor_fields(task, to_provider=prov, do_not_auto_dispatch=True)
        # Keep current waiting/blocked status class; only replace generic awaiting_ide_claim.
        status = str(task.get("status") or "")
        if status not in {"awaiting_ide_claim", "waiting_for_binding", "queued"}:
            fields.pop("status", None)
        coll.update_one({"task_id": tid}, {"$set": fields, "$inc": {"revision": 1}})
        aligned.append(tid)
    binding = repair_stale_binding_validations(limit=limit, db=coll_db)
    return {
        "ok": True,
        "aligned": aligned,
        "aligned_count": len(aligned),
        "binding_repair": binding,
    }
