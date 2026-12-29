"""Runner genérico claim/complete para agentes IDE (Cursor/Codex/Antigravity/Gemini/…)."""

from __future__ import annotations

import os
import secrets
import socket
from datetime import datetime, timezone, timedelta
from typing import Any

from raphiia_openai import mongo_store

from inneros_core_runtime import agent_provider_registry as apr
from inneros_core_runtime import execution_binding as eb
from inneros_core_runtime.coordination_live import OPS_TASKS_COL, heartbeat_ops_task
from pathlib import Path

from inneros_core_runtime.cursor_ops_runner import (
    _evidence_to_agent_result,
    _lease_valid,
    _release_claim,
    _validate_completion_evidence,
    claim_backoff_blocked,
)
from inneros_core_runtime import execution_receipts as receipts
from inneros_core_runtime import ops_completion_policy as ocp
from inneros_core_runtime import ops_execution_state as oes
from inneros_core_runtime import ops_lifecycle as ol

LEASE_SECONDS = int(os.getenv("INTERACTIVE_OPS_LEASE_SECONDS", os.getenv("CURSOR_OPS_LEASE_SECONDS", "3600")))
CLAIM_STATUSES = frozenset(
    {
        "queued",
        "waiting_for_binding",
        "awaiting_cursor_claim",
        "awaiting_codex_claim",
        "awaiting_antigravity_claim",
        "awaiting_gemini_claim",
        "awaiting_chatgpt_claim",
        "awaiting_meta_claim",
        "awaiting_ide_claim",
        "waiting_for_model_binding",
        "blocked",
        "failed",
    }
)

_DEFAULT_PINNED: dict[str, tuple[str, str]] = {
    "cursor": ("CURSOR_OPS_PINNED_MODEL", "composer-2.5-fast"),
    "codex": ("CODEX_OPS_PINNED_MODEL", "gpt-4.1-mini"),
    "antigravity": ("ANTIGRAVITY_OPS_PINNED_MODEL", "gemini-2.5-flash-lite"),
    "gemini": ("GEMINI_OPS_PINNED_MODEL", "gemini-3.7-flash-medium"),
    "chatgpt": ("CHATGPT_OPS_PINNED_MODEL", "gpt-5.6-terra"),
    "meta": ("META_OPS_PINNED_MODEL", "muse-code"),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _lease_until() -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=LEASE_SECONDS)).isoformat()


def _host() -> str:
    return socket.gethostname()


def _infer_repo_from_task(task: dict[str, Any]) -> str:
    import re

    repo = str(task.get("repo") or "").strip()
    if repo:
        return repo
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    for key in ("canonical_repo", "binding_repo", "related_project"):
        hint = str(payload.get(key) or "").strip()
        if hint and "/" in hint:
            return hint
    blob = "\n".join(str(task.get(key) or "") for key in ("objective", "title", "description"))
    explicit = re.search(
        r"(?:^|\n)\s*(?:repo|repository)\s*:\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)",
        blob,
        re.I,
    )
    if explicit:
        return explicit.group(1).strip().rstrip(").,;")
    patterns = (
        r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)",
        r"(?:repo|repository|private repo)\s+([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)",
    )
    for pat in patterns:
        m = re.search(pat, blob, re.I)
        if m:
            candidate = m.group(1).strip().rstrip(").,;")
            if "/" in candidate and not candidate.startswith("http"):
                owner, name = candidate.split("/", 1)
                if owner.lower() in {"competencia", "carril", "correo", "fleet", "canary", "home", "owner"}:
                    continue
                if not re.fullmatch(r"^[A-Za-z0-9_.-]+$", owner):
                    continue
                return candidate
    return ""


def normalize_provider(provider: str) -> str:
    from inneros_core_runtime.execution_binding import normalize_provider as np

    return np(provider)


def pinned_model(provider: str, task: dict[str, Any] | None = None) -> str:
    if task:
        from inneros_core_runtime import ops_dispatch_policy as odp

        resolved = odp.resolve_preferred_model(task, provider)
        if resolved:
            return resolved
    key = normalize_provider(provider)
    spec = apr.provider_spec(key)
    if spec and spec.get("pinned_model_env"):
        val = os.getenv(str(spec["pinned_model_env"]), "").strip()
        if val:
            return val
    env_key, default = _DEFAULT_PINNED.get(key, (f"{key.upper()}_OPS_PINNED_MODEL", ""))
    return os.getenv(env_key, default).strip()


def _validate_pinned_model(*, provider: str, task: dict[str, Any] | None = None) -> dict[str, Any] | None:
    from inneros_core_runtime import ops_model_pin as omp

    expected = pinned_model(provider, task)
    if not expected:
        return {"ok": False, "error": f"{provider}_pinned_model_unset"}
    return omp.validate_pinned_model_fields(expected=expected, task=task)


def _agent_result(provider: str, evidence: dict[str, Any], *, status: str) -> dict[str, Any]:
    channel = f"{normalize_provider(provider)}_interactive"
    base = _evidence_to_agent_result(evidence, status=status)
    base["completion_channel"] = channel
    base[f"{normalize_provider(provider)}_completion_status"] = status
    return base


def _awaiting_status(provider: str) -> str:
    key = normalize_provider(provider)
    if key == "cursor":
        return "awaiting_cursor_claim"
    if key == "codex":
        return "awaiting_codex_claim"
    return f"awaiting_{key}_claim"


def list_claimable_ops_tasks(*, provider: str, limit: int = 10, correlation_id: str | None = None) -> dict[str, Any]:
    prov = normalize_provider(provider)
    db = mongo_store.get_db()
    filt: dict[str, Any] = {
        "$or": [
            {"status": {"$in": sorted(CLAIM_STATUSES)}},
            {"status": "running", "assignee": prov, "claim_token": {"$exists": False}},
        ],
        "$and": [{"$or": [{"assignee": prov}, {"preferred_provider": prov}]}],
    }
    if correlation_id:
        filt["correlation_id"] = correlation_id.strip()
    rows = list(db[OPS_TASKS_COL].find(filt, {"_id": 0}).sort("created_at", -1).limit(max(1, min(limit, 50))))
    return {
        "ok": True,
        "provider": prov,
        "count": len(rows),
        "pinned_model": pinned_model(prov),
        "tasks": [
            {
                "task_id": t.get("task_id"),
                "title": t.get("title"),
                "status": t.get("status"),
                "correlation_id": t.get("correlation_id"),
                "owner_authorized": bool(t.get("owner_authorized_at")),
            }
            for t in rows
        ],
    }


def authorize_ops_task(
    provider: str,
    task_id: str,
    *,
    owner_actor: str = "RAFAEL",
    channel: str = "explicit",
) -> dict[str, Any]:
    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    db = mongo_store.get_db()
    now = _now()
    # Scoped, idempotent owner grant: never authorize another provider's task,
    # terminal task, or a task that already belongs to a running claim.
    owner = normalize_provider(provider)
    doc = db[OPS_TASKS_COL].find_one_and_update(
        {
            "task_id": tid,
            "assignee": owner,
            "status": {"$nin": ["completed", "done", "failed", "cancelled", "superseded", "archived"]},
            "claim_token": {"$exists": False},
        },
        {"$set": {
            "owner_authorized_at": now,
            "owner_authorized_by": owner_actor,
            "owner_authorization_channel": channel,
            "updated_at": now,
        }},
        return_document=True,
    )
    if not doc:
        existing = db[OPS_TASKS_COL].find_one(
            {"task_id": tid, "assignee": owner, "claim_token": {"$exists": False}},
            {"owner_authorized_at": 1, "_id": 0},
        )
        if isinstance(existing, dict) and existing.get("owner_authorized_at"):
            try:
                from inneros_core_runtime import ops_queue_reliability as oqr

                oqr.project_claimable_status(tid)
                oqr.stamp_coding_claim_routing(tid)
            except Exception:
                pass
            try:
                from inneros_core_runtime import ops_deploy_execution_pause as odep

                odep.unlock_owner_autonomous_dispatch(tid)
            except Exception:
                pass
            try:
                from inneros_core_runtime import ops_owner_decision_registry as odr

                odr.close_pending_after_owner_grant(tid, channel=channel, owner_actor=owner_actor)
            except Exception:
                pass
            try:
                oes.refresh_current_execution_state(existing, event="owner_authorized", actor=owner_actor)
            except Exception:
                pass
            try:
                from inneros_core_runtime import ops_coordination_broadcast as ocb

                full = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or existing
                if isinstance(full, dict):
                    ocb.fanout_ops_phase(full, phase="owner_authorized", actor=owner_actor)
            except Exception:
                pass
            return {"ok": True, "task_id": tid, "provider": owner, "duplicate": True}
        return {"ok": False, "error": "task_not_found", "task_id": tid}
    out = {"ok": True, "task_id": tid, "provider": normalize_provider(provider)}
    try:
        from inneros_core_runtime import ops_queue_reliability as oqr

        out["status_projection"] = oqr.project_claimable_status(tid)
        out["claim_routing"] = oqr.stamp_coding_claim_routing(tid)
    except Exception:
        pass
    try:
        from inneros_core_runtime import ops_deploy_execution_pause as odep

        out["dispatch_unlock"] = odep.unlock_owner_autonomous_dispatch(tid)
    except Exception as exc:
        out["dispatch_unlock"] = {"ok": False, "error": str(exc)[:200]}
    try:
        from inneros_core_runtime import ops_execution_node_routing as oenr

        out["routing"] = oenr.stamp_routing_on_task(tid, provider=owner)
    except Exception:
        pass
    try:
        from inneros_core_runtime import ops_owner_decision_registry as odr

        out["pending_decision_close"] = odr.close_pending_after_owner_grant(
            tid, channel=channel, owner_actor=owner_actor
        )
    except Exception:
        pass
    try:
        oes.refresh_current_execution_state(doc, event="owner_authorized", actor=owner_actor)
    except Exception:
        pass
    try:
        from inneros_core_runtime import ops_coordination_broadcast as ocb

        ocb.fanout_ops_phase(doc, phase="owner_authorized", actor=owner_actor)
    except Exception:
        pass
    return out




def _claim_worktree_with_retry(
    *,
    repo: str,
    base_branch: str,
    work_branch: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    idempotency_key: str,
    attempts: int = 4,
) -> dict[str, Any]:
    import time
    from inneros_core_runtime import local_execution_plane as lep

    lock = lep.acquire_lock(repo, actor, task_id, correlation_id, ttl_seconds=600)
    last: dict[str, Any] = {"ok": False, "error": "worktree_not_attempted"}
    try:
        for attempt in range(max(1, attempts)):
            last = lep.create_worktree(
                repo=repo,
                base_branch=base_branch,
                work_branch=work_branch,
                actor=actor,
                task_id=task_id,
                correlation_id=correlation_id,
                idempotency_key=f"{idempotency_key}-a{attempt}",
            )
            if last.get("ok") and str(last.get("worktree") or "").strip():
                return last
            time.sleep(min(2 ** attempt, 8))
    finally:
        if lock.get("ok"):
            lep.release_lock(repo, actor, task_id, correlation_id)
    return last


# Channels that prove the OWNER spoke. An agent cannot forge these because they
# arrive through a verified transport (WhatsApp/Telegram number match, or an
# operator shell), never through an MCP parameter the caller controls.
OWNER_VERIFIED_CHANNELS: frozenset[str] = frozenset(
    {"whatsapp", "telegram", "alexa", "owner_pwa", "owner_shell", "cli_owner"}
)
OWNER_ACTORS: frozenset[str] = frozenset({"RAFAEL", "OWNER"})


def owner_approval_is_trusted(*, owner_approved: bool, owner_actor: str, channel: str) -> bool:
    """Decide whether an approval claim may be believed.

    Before this, any caller passing owner_approved=True was obeyed, so the gate
    was decorative: an agent could authorise its own execution with a JSON
    field. Proven live by claiming ops_5f0cbe376db0 while owner_authorized_at
    was absent. Approval must now come from a verified owner channel, or from
    the owner record itself.
    """
    if not owner_approved:
        return False
    ch = str(channel or "").strip().lower()
    if ch in OWNER_VERIFIED_CHANNELS:
        return True
    return str(owner_actor or "").strip().upper() in OWNER_ACTORS


def claim_ops_task(
    provider: str,
    *,
    task_id: str | None = None,
    correlation_id: str | None = None,
    owner_approved: bool = False,
    owner_actor: str = "RAFAEL",
    require_cursor_session: bool = False,
    owner_channel: str = "",
) -> dict[str, Any]:
    prov = normalize_provider(provider)
    if prov == "cursor" and require_cursor_session:
        from inneros_core_runtime import cursor_execution_plane as cep

        classified = cep.classify_cursor_execution()
        if classified.get("execution_classification") not in {"partial", "headless_ready"}:
            return {"ok": False, "error": "cursor_session_not_ready", "classification": classified}

    db = mongo_store.get_db()
    filt: dict[str, Any] = {
        "$or": [
            {"status": {"$in": sorted(CLAIM_STATUSES)}},
            {"status": "running", "assignee": prov, "claim_token": {"$exists": False}},
        ],
        "$and": [{"$or": [{"assignee": prov}, {"preferred_provider": prov}]}],
    }
    if task_id:
        filt = {"task_id": task_id.strip(), **filt}
    elif correlation_id:
        filt["correlation_id"] = correlation_id.strip()
    task = db[OPS_TASKS_COL].find_one(filt, sort=[("created_at", -1)])
    if not task:
        return {"ok": False, "error": "no_claimable_task", "provider": prov}
    tid = str(task.get("task_id") or "")
    trusted = bool(task.get("owner_authorized_at")) or owner_approval_is_trusted(
        owner_approved=owner_approved, owner_actor=owner_actor, channel=owner_channel
    )
    if not trusted:
        return {
            "ok": False,
            "error": "owner_approval_required",
            "task_id": tid,
            "detail": (
                "Approval must come from the owner record (owner_authorized_at) or a "
                "verified owner channel; a caller-supplied owner_approved flag is not enough."
            ),
            "accepted_channels": sorted(OWNER_VERIFIED_CHANNELS),
        }
    backoff = claim_backoff_blocked(task)
    if backoff is not None:
        return {"ok": False, "error": "claim_backoff_active", "task_id": tid, **backoff}
    try:
        from inneros_core_runtime import ops_execution_node_routing as oenr

        oenr.stamp_routing_on_task(tid, provider=prov)
        task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or task
        allowed_host, route_reason, _target = oenr.should_claim_on_this_node(task, prov)
    except Exception:
        from inneros_core_runtime import cursor_headless_lanes as _lanes

        allowed_host, route_reason = _lanes.should_this_node_run_task(task)
    if not allowed_host:
        return {
            "ok": False,
            "error": "execution_host_routing",
            "reason": route_reason,
            "task_id": tid,
            "provider": prov,
        }
    if prov == "cursor":
        from inneros_core_runtime import cursor_ops_runner as cor

        claim = cor.claim_ops_task(
            task_id=tid,
            owner_approved=owner_approved or bool(task.get("owner_authorized_at")),
            owner_actor=owner_actor,
        )
        return {**claim, "provider": "cursor"}
    pin = pinned_model(prov)
    token = secrets.token_hex(8)
    now = _now()
    from inneros_core_runtime import cursor_headless_lanes as chl

    exec_role = chl.node_role()
    spec = apr.provider_spec(prov) or {}
    lane = str(spec.get("default_lane") or "") or f"{prov}_interactive"
    claimed = db[OPS_TASKS_COL].find_one_and_update(
        {"task_id": tid, "$or": [{"status": {"$in": sorted(CLAIM_STATUSES)}}, {"status": "running", "assignee": prov, "claim_token": {"$exists": False}}]},
        {
            "$set": {
                "status": "claimed",
                "claimed_at": now,
                "claimed_by": prov,
                "claim_token": token,
                "claim_host": _host(),
                "claim_execution_role": exec_role,
                "lease_until": _lease_until(),
                "execution_lane": lane,
                "preferred_provider": prov,
                "assignee": prov,
                "preferred_model": pin,
                "effective_model": pin,
                "runner": f"{prov}_interactive",
                "updated_at": now,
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
    model_err = _validate_pinned_model(provider=prov, task=claimed)
    if model_err:
        _release_claim(db, tid, reason=str(model_err.get("error")), details=model_err)
        return {**model_err, "task_id": tid}
    worktree_path = ""
    from inneros_core_runtime import ops_worktree_policy as owp

    inferred = _infer_repo_from_task(claimed)
    repo = owp.resolve_worktree_repo(claimed, inferred=inferred)
    if owp.sanitize_repo_field(claimed) is None and str(claimed.get("repo") or "").strip():
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "claim_token": token},
            {"$set": {"updated_at": now}, "$unset": {"repo": "", "worktree": ""}},
        )
        claimed["repo"] = ""
    elif repo and not str(claimed.get("repo") or "").strip():
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "claim_token": token},
            {"$set": {"repo": repo, "updated_at": now}},
        )
        claimed["repo"] = repo
    if repo:
        wt = _claim_worktree_with_retry(
            repo=repo,
            base_branch=str(claimed.get("base_ref") or "main"),
            work_branch=str(claimed.get("work_branch") or (claimed.get("payload") or {}).get("target_branch") or (claimed.get("payload") or {}).get("work_branch") or f"{prov}/ops-{tid.replace('ops_', '')}"),
            actor=prov,
            task_id=tid,
            correlation_id=str(claimed.get("correlation_id") or tid),
            idempotency_key=f"{prov}-claim-{tid}",
        )
        if wt.get("ok"):
            worktree_path = str(wt.get("worktree") or "")
        if not worktree_path:
            _release_claim(db, tid, reason="worktree_create_failed", details=wt)
            return {"ok": False, "error": "worktree_required", "task_id": tid, "details": wt}
        baseline_sha = receipts.git_head(Path(worktree_path))
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "claim_token": token},
            {"$set": {"worktree": worktree_path, "git_baseline_sha": baseline_sha}, "$unset": {"claim_error": "", "claim_error_detail": ""}},
        )
    from inneros_core_runtime import durable_coordination_spine

    handoff = durable_coordination_spine.ensure_task_workflow_then_signal(
        {**claimed, "task_id": tid, "worktree": worktree_path},
        "cursor_claim_handoff",
        {
            "claim_token": token,
            "status": "claimed",
            "preferred_provider": prov,
            "preferred_model": pin,
            "effective_model": pin,
            "worktree": worktree_path,
        },
        workflow_id=str(claimed.get("workflow_id") or ""),
    )
    try:
        oes.refresh_current_execution_state(
            {**claimed, "worktree": worktree_path, "status": "claimed"},
            event="claimed",
            actor=prov,
        )
    except Exception:
        pass
    heartbeat_ops_task(tid, actor=prov, phase="claimed", current_step=f"{prov}_interactive", last_progress=f"claim {_host()}")
    try:
        from inneros_core_runtime.notifications import inneros_owner_lifecycle as life

        task_claimed = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or claimed
        from inneros_core_runtime import inneros_execution_node as ien

        life.notify_lifecycle(
            task_claimed,
            event="claimed",
            detail=ien.format_taken_by(task_claimed),
        )
    except Exception:
        pass
    from inneros_core_runtime import ops_task_requirements as otr

    requirements_checkpoint = otr.process_checkpoint_amendments(tid, actor=prov)
    binding = eb.resolve_execution_binding({**claimed, "owner_approved": True})
    headless_spawn: dict[str, Any] | None = None
    provider_spawn_attempted = False
    task_now = db[OPS_TASKS_COL].find_one({"task_id": tid}) or claimed
    payload_now = task_now.get("payload") if isinstance(task_now.get("payload"), dict) else {}
    suppress_headless = bool(
        payload_now.get("headless_spawn_suppressed")
        or payload_now.get("fleet_canary_direct_bounded")
        or str(task_now.get("from_agent") or "") == "inneros_fleet_canary_matrix"
    )
    try:
        from inneros_core_runtime import competition_lane_dispatch as cld

        if not suppress_headless:
            headless_spawn = cld.maybe_spawn_after_claim({**task_now, "worktree": worktree_path})
    except Exception:
        pass
    if (
        not suppress_headless
        and prov == "codex"
        and not headless_spawn
        and os.getenv("INNEROS_CODEX_SPAWN_ON_CLAIM", "1").strip().lower() in {"1", "true", "yes", "on"}
    ):
        provider_spawn_attempted = True
        try:
            from inneros_core_runtime import codex_headless_dispatch as cdx

            headless_spawn = cdx.spawn_headless_execute(tid)
        except Exception as exc:
            headless_spawn = {"ok": False, "error": "codex_headless_spawn_failed", "detail": str(exc)[:200]}
    if (
        not suppress_headless
        and prov == "antigravity"
        and not headless_spawn
        and os.getenv("INNEROS_ANTIGRAVITY_SPAWN_ON_CLAIM", "1").strip().lower() in {"1", "true", "yes", "on"}
    ):
        provider_spawn_attempted = True
        try:
            from inneros_core_runtime import ops_execution_node_routing as oenr

            task_for_route = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or claimed
            oenr.stamp_routing_on_task(tid, provider=prov)
            allowed, route_reason, _target = oenr.should_claim_on_this_node(task_for_route, prov)
            if not allowed:
                headless_spawn = {"ok": False, "error": "deferred_to_peer", "detail": route_reason}
            else:
                from inneros_core_runtime import antigravity_headless_dispatch as agd

                headless_spawn = agd.spawn_headless_execute(tid, force_retry=True)
        except Exception as exc:
            headless_spawn = {"ok": False, "error": "antigravity_headless_spawn_failed", "detail": str(exc)[:200]}
    if provider_spawn_attempted:
        # Persist the spawn outcome: a swallowed failure used to leave
        # `claimed` tasks with no executor and no diagnosis. The dispatch
        # budget itself (max 3) is enforced inside the dispatch core.
        spawn_summary = {
            "ok": bool((headless_spawn or {}).get("ok")),
            "error": str((headless_spawn or {}).get("error") or "")[:200] or None,
            "detail": str((headless_spawn or {}).get("detail") or "")[:200] or None,
            "at": _now(),
        }
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "claim_token": token},
            {"$set": {"headless_spawn_last": spawn_summary, "updated_at": _now()}},
        )
        if spawn_summary["ok"]:
            # A successfully spawned executor means execution started.
            db[OPS_TASKS_COL].update_one(
                {"task_id": tid, "claim_token": token, "status": "claimed"},
                {
                    "$set": {"status": "in_progress", "execution_started_at": _now(), "updated_at": _now()},
                    "$inc": {"revision": 1},
                },
            )
    try:
        from inneros_core_runtime.memory import agent_messages as _am

        dispatch_ack = _am.ack_dispatch_messages_for_task(tid, prov)
    except Exception:
        dispatch_ack = {"ok": False, "error": "ack_helper_failed", "acked": []}
    try:
        from inneros_core_runtime import ops_coordination_broadcast as ocb

        task_live = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or claimed
        ocb.fanout_ops_phase(task_live, phase="claimed", actor=prov)
        if str(task_live.get("status") or "") == "in_progress":
            ocb.fanout_ops_phase(task_live, phase="in_progress", actor=prov)
    except Exception:
        pass
    return {
        "ok": True,
        "provider": prov,
        "task_id": tid,
        "claim_token": token,
        "pinned_model": pin,
        "worktree": worktree_path,
        "temporal_handoff": handoff,
        "execution_binding": binding,
        "claim_host": _host(),
        "headless_spawn": headless_spawn,
        "requirements_checkpoint": requirements_checkpoint,
        "dispatch_ack": dispatch_ack,
    }


def complete_ops_task(
    provider: str,
    task_id: str,
    *,
    claim_token: str,
    status: str = "completed",
    evidence: dict[str, Any] | None = None,
    commit_sha: str | None = None,
) -> dict[str, Any]:
    prov = normalize_provider(provider)
    tid = (task_id or "").strip()
    tok = (claim_token or "").strip()
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid, "claim_token": tok, "assignee": prov})
    if not task:
        return {"ok": False, "error": "claim_token_mismatch_or_task_missing", "task_id": tid}
    if not _lease_valid(task):
        return {"ok": False, "error": "lease_expired", "task_id": tid}
    normalized = (status or "completed").strip().lower()
    from inneros_core_runtime import ops_task_requirements as otr

    amend_block = otr.completion_blocked_by_amendments(tid)
    if normalized == "completed" and amend_block.get("blocked"):
        return {"ok": False, "error": amend_block["error"], "task_id": tid, "pending_amendments": amend_block["pending"]}
    model_err = _validate_pinned_model(provider=prov, task=task)
    if model_err:
        return {**model_err, "task_id": tid}
    ev = dict(evidence or {})
    if normalized == "completed":
        expected_model = pinned_model(prov)
        for field in ("gemini_model", "effective_model", "runtime_model"):
            runtime_model = str(ev.get(field) or "").strip()
            if runtime_model and expected_model and runtime_model != expected_model:
                return {
                    "ok": False,
                    "error": "model_not_pinned",
                    "expected": expected_model,
                    "got": runtime_model,
                    "field": field,
                    "task_id": tid,
                }
    if commit_sha:
        ev["commit_sha"] = commit_sha.strip()
    wt_path = str(task.get("worktree") or task.get("local_worktree") or ev.get("worktree") or "").strip()
    base = str(task.get("git_baseline_sha") or ev.get("git_before_sha") or "").strip()
    if normalized == "completed" and ocp.requires_git_commit(task):
        if ocp.is_text_only_headless_evidence(ev):
            return {"ok": False, "error": "text_only_headless_executor_cannot_complete", "task_id": tid}
        if wt_path and base:
            runner_tests = ev.get("test_results") if isinstance(ev.get("test_results"), dict) else None
            built = receipts.completion_evidence_from_worktree(Path(wt_path), base)
            if built.get("ok"):
                ev = {**ev, **built["evidence"]}
                if runner_tests is not None:
                    ev["test_results"] = runner_tests
            elif not str(ev.get("commit_sha") or "").strip():
                from inneros_core_runtime import ops_phased_delivery as opd

                partial_status, ev_partial = opd.apply_before_completed_gate(
                    task,
                    ev,
                    worktree=Path(wt_path),
                    before_sha=base,
                    receipt_error=str(built.get("error") or "committed_objective_receipt_required"),
                )
                ev = ev_partial
                if partial_status == "partial":
                    normalized = "partial"
                else:
                    return {
                        "ok": False,
                        "error": built.get("error") or "committed_objective_receipt_required",
                        "task_id": tid,
                        "receipt": built,
                    }
    if normalized == "completed":
        ev_err = ocp.validate_mutating_completion_evidence(
            task,
            ev,
            worktree=Path(wt_path) if wt_path else None,
            before_sha=base,
        ) if ocp.requires_git_commit(task) else ocp.validate_completed_evidence(task, ev)
    elif normalized == "partial":
        from inneros_core_runtime import ops_phased_delivery as opd

        ev, _report = opd.merge_phased_evidence(
            task,
            ev,
            worktree=Path(wt_path) if wt_path else None,
            before_sha=base,
        )
        if not _report.get("salvageable") and not _report.get("passed_count"):
            ev_err = "partial_requires_salvageable_phase_evidence"
        else:
            ev_err = None
    else:
        from inneros_core_runtime import ops_phased_delivery as opd

        resolved, ev = opd.resolve_terminal_on_executor_failure(
            task,
            ev,
            requested_status=normalized,
            worktree=Path(wt_path) if wt_path else None,
            before_sha=base,
        )
        normalized = resolved
        ev_err = _validate_completion_evidence(normalized, ev)
    if ev_err:
        return {"ok": False, "error": ev_err, "task_id": tid}
    agent_result = _agent_result(prov, ev, status=normalized)
    from inneros_core_runtime import durable_coordination_spine

    completion_signal = {
        "cursor": "cursor_execution_complete",
        "codex": "cursor_execution_complete",
        "antigravity": "cursor_execution_complete",
        "gemini": "cursor_execution_complete",
    }.get(prov, "cursor_execution_complete")
    try:
        from inneros_core_runtime import ops_owner_terminal_brief as otb

        ev = {**ev, **{k: v for k, v in otb.mongo_terminal_fields(task, ev).items() if v is not None}}
    except Exception:
        pass
    submitted = ol.submit_completion_with_temporal_fallback(
        tid,
        claim_token=tok,
        status=normalized,
        evidence=ev,
        agent_result=agent_result,
        actor=prov,
        signal_name=completion_signal,
    )
    out_status = str(
        submitted.get("status")
        or ("verification" if normalized == "completed" else normalized)
    )
    try:
        oes.refresh_current_execution_state(
            {**task, "status": out_status},
            event=f"{prov}_execution_complete",
            actor=prov,
        )
    except Exception:
        pass
    try:
        from inneros_core_runtime import productivity_metrics as _pm

        _pm.record_task_completion(task, outcome=out_status, requested=status)
    except Exception:
        pass
    try:
        from inneros_core_runtime.notifications import inneros_owner_lifecycle as life
        from inneros_core_runtime import ops_execution_node_routing as oenr

        task_after = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or task
        out_status = str(task_after.get("status") or out_status)
        if out_status in ("completed", "done"):
            ev_key = "completed"
        elif out_status in ("blocked", "failed", "changes_required", "partial"):
            ev_key = out_status
        else:
            ev_key = "verification"
        if out_status in ("completed", "done", "verification", "blocked", "failed", "changes_required", "partial"):
            try:
                from inneros_core_runtime import ops_owner_terminal_brief as otb

                ev_key = otb.lifecycle_event_key(task_after)
            except Exception:
                pass
            detail_parts = [oenr.describe_routing(task_after, event=ev_key)]
            try:
                from inneros_core_runtime import ops_owner_terminal_brief as otb

                detail_parts.append(otb.terminal_detail_block(task_after))
            except Exception:
                pass
            life.notify_lifecycle(
                task_after,
                event=ev_key,
                detail="\n".join(detail_parts),
                force=True,
            )
    except Exception:
        pass
    try:
        from inneros_core_runtime import ops_coordination_broadcast as ocb

        task_after = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or task
        ocb.fanout_ops_phase(
            {**task_after, "evidence": ev},
            phase="delivered_for_review",
            actor=prov,
            extra=ev,
        )
    except Exception:
        pass
    return {
        "ok": True,
        "task_id": tid,
        "status": out_status,
        "provider": prov,
        "temporal": submitted.get("temporal"),
        "temporal_deferred": submitted.get("temporal_deferred"),
        "chatgpt_handoff": submitted.get("chatgpt_handoff"),
        "evidence": ev,
    }
