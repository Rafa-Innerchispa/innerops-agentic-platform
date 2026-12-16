"""Shared fail-closed admission policy for automatic InnerOS task claims.

An inbox ACK is never execution. Auto-claim requires a persisted owner
authorization, the assigned runner's readiness, and a claimable lifecycle
state. Never treat a self-declared payload flag as owner authorization.
"""
from __future__ import annotations

import os
from typing import Any

WAITING = frozenset({"queued", "waiting_for_binding", "waiting_for_model_binding", "awaiting_ide_claim"})
ACTIVE = frozenset({"claimed", "in_progress", "running", "verification"})
TERMINAL = frozenset({"completed", "done", "failed", "cancelled", "canceled", "superseded", "archived"})
PAUSED = frozenset({"awaiting_deploy_approval", "blocked_with_cause"})
INTERNAL_ALIASES = frozenset({
    "dev_swarm", "dev-swarm", "ralfia", "local", "temporal",
    "local-amd-5", "local-intel-4", "local_amd_5", "local_intel_4",
})


def _provider(task: dict[str, Any]) -> str:
    return str(task.get("assignee") or task.get("assigned_to") or task.get("preferred_provider") or "").strip().lower().replace("_", "-")


def claim_admission(
    task: dict[str, Any],
    *,
    provider: str,
    ready: bool,
    not_ready_reason: str = "provider_not_ready",
) -> dict[str, Any]:
    """Classify without claiming, changing status, or transferring a worktree."""
    owner = _provider(task)
    target = provider.strip().lower().replace("_", "-")
    status = str(task.get("status") or "").strip().lower()
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    result: dict[str, Any] = {
        "task_id": str(task.get("task_id") or ""),
        "provider": target,
        "status": status,
        "eligible": False,
    }

    def denied(reason: str) -> dict[str, Any]:
        return {**result, "reason": reason}

    if owner != target:
        return denied("different_assignee")
    if status in TERMINAL:
        return denied("terminal_task")
    if status in PAUSED:
        return denied("execution_paused_awaiting_owner")
    from inneros_core_runtime import ops_deploy_execution_pause as odep
    from inneros_core_runtime.ops_headless_execution_policy import PAID_HEADLESS_PROVIDERS, headless_denial
    from inneros_core_runtime.ops_local_execution_policy import local_execution_denial

    # Park ONLY non-recoverable loop errors, before the manual_dispatch_only check,
    # so a demonstrably stuck IDE task parks with an actionable reason instead of
    # looping or being hidden behind a generic manual-only denial. Recoverable
    # plumbing errors (e.g. worktree_create_failed / repo_not_allowlisted on a
    # repo-optional operational task) must NOT permanently deny owner-approved
    # auto-claim.
    _park_claim_errors = frozenset(
        {
            "interactive_handoff_required",
            "resource_execution_budget_exhausted",
            "headless_dispatch_budget_exhausted",
            "zombie:resource_execution_budget_exhausted",
            "zombie:interactive_handoff_required",
            "zombie:headless_dispatch_budget_exhausted",
        }
    )
    claim_err = str(task.get("claim_error") or "").strip()
    if claim_err:
        err_norm = claim_err
        while err_norm.startswith("queue_reconcile:"):
            err_norm = err_norm[len("queue_reconcile:") :].strip()
        if err_norm in _park_claim_errors or err_norm.startswith("zombie:"):
            try:
                from inneros_core_runtime import execution_binding as _eb

                binding = _eb.resolve_execution_binding(task)
                if str(binding.get("runner") or "") == _eb.INTERACTIVE_IDE_RUNNER:
                    return denied("requires_ide_session_handoff")
            except Exception:
                pass

    manual_only = bool(task.get("do_not_auto_dispatch")) or bool(payload.get("do_not_auto_dispatch"))
    if manual_only and not odep.owner_autonomous_dispatch_unlocked(task):
        return denied("manual_dispatch_only")

    if odep.execution_automation_frozen(task):
        return denied("execution_automation_frozen")
    if task.get("execution_stop") or task.get("superseded_by"):
        return denied("task_stopped_or_superseded")
    local_block = local_execution_denial(task, provider=target)
    if local_block:
        return denied(local_block)
    if target in PAID_HEADLESS_PROVIDERS and status in ACTIVE:
        paid_block = headless_denial(task, provider=target, check_budget=True)
        if paid_block:
            return denied(paid_block)
    if target in PAID_HEADLESS_PROVIDERS and status not in ACTIVE:
        # Waiting tasks were previously admitted without checking whether the
        # headless runner could ever spawn them; the claim then died with
        # zombie:interactive_lane and looped. Deny structural headless blocks
        # before claim_token/owner auth exist.
        preclaim_block = preclaim_headless_denial(task, provider=target)
        if preclaim_block:
            return denied(preclaim_block)
    if status in ACTIVE:
        return denied("already_claimed" if task.get("claim_token") else "active_without_claim")
    if target in INTERNAL_ALIASES:
        if status != "proposed":
            return denied("internal_task_not_proposed")
    elif status not in WAITING and status != f"awaiting_{target}_claim":
        return denied("not_claimable_state")
    if target not in INTERNAL_ALIASES and not task.get("owner_authorized_at"):
        # payload.owner_approved and autonomy prose are not authenticated grants.
        return denied("owner_authorization_not_recorded")
    if not ready:
        return denied(not_ready_reason)
    return {**result, "eligible": True, "reason": "ready_for_claim"}


def _autopilot_owner_trust_enabled() -> bool:
    return os.getenv("INNEROS_OPS_OWNER_AUTH_AUTOPILOT", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def preclaim_headless_denial(task: dict[str, Any], *, provider: str) -> str:
    """Block autopilot claim/trust for tasks that cannot run headless.

    Unlike ``headless_denial`` this runs before claim_token/owner_authorized_at
    exist, so it checks only the structural blockers: interactive lane without
    an explicit IDE headless opt-in, or a binding that requires an IDE session.
    Verified owner channels still unlock autonomous dispatch.
    """
    from inneros_core_runtime import ops_deploy_execution_pause as odep
    from inneros_core_runtime.ops_headless_execution_policy import PAID_HEADLESS_PROVIDERS

    target = (provider or "").strip().lower().replace("_", "-")
    if target not in PAID_HEADLESS_PROVIDERS:
        return ""
    if odep.owner_autonomous_dispatch_unlocked(task):
        return ""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    try:
        from inneros_core_runtime import ops_dispatch_policy as odp

        if odp.ide_headless_automation_requested(task, target):
            return ""
    except Exception:
        pass
    if any(
        "interactive" in str(source.get("execution_lane") or "").lower()
        for source in (task, payload)
    ):
        return "interactive_lane"
    return ""


def maybe_record_autopilot_owner_auth(task: dict[str, Any], *, provider: str) -> dict[str, Any]:
    """Record owner_authorized_at for private-cluster autopilot (not a WhatsApp ACK).

    Gated by INNEROS_OPS_OWNER_AUTH_AUTOPILOT. Never applies to do_not_auto_dispatch tasks.
    """
    if not _autopilot_owner_trust_enabled():
        return {"ok": False, "skipped": "autopilot_owner_trust_disabled"}
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if bool(task.get("do_not_auto_dispatch")) or bool(payload.get("do_not_auto_dispatch")):
        return {"ok": False, "skipped": "manual_dispatch_only"}
    if task.get("owner_authorized_at"):
        return {"ok": True, "skipped": "already_authorized", "task_id": str(task.get("task_id") or "")}
    # Never mint autopilot_trust for a task the headless runner cannot spawn:
    # interactive lanes without an explicit IDE headless opt-in were claimed,
    # failed with zombie:interactive_lane, and looped forever.
    preclaim_denial = preclaim_headless_denial(task, provider=provider)
    if preclaim_denial:
        return {
            "ok": False,
            "skipped": preclaim_denial,
            "task_id": str(task.get("task_id") or ""),
        }
    from inneros_core_runtime import interactive_ops_runner as ior

    tid = str(task.get("task_id") or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    return ior.authorize_ops_task(
        provider,
        tid,
        owner_actor=str(os.getenv("RALFIA_OWNER_ID") or "INNEROS_AUTOPILOT"),
        channel="autopilot_trust",
    )


def scan_claimable_tasks(
    *,
    provider: str,
    statuses: set[str] | frozenset[str] | list[str],
    assignee_fields: tuple[str, ...],
    seen: set[str] | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Wide claimable scan to avoid starvation behind ineligible tasks.

    ``list_claimable_ops_tasks`` returns only the most recent window; when that
    window is full of manual-only / IDE-handoff tasks, an older eligible task
    would never be inspected. This scans deeper without changing admission
    policy (callers still run ``claim_admission`` on every candidate).
    """
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    prov = (provider or "").strip().lower().replace("_", "-")
    fields = [f for f in assignee_fields if f]
    if not prov or not fields:
        return []
    status_list = sorted({str(s) for s in statuses if str(s)})
    if not status_list:
        return []
    filt: dict[str, Any] = {
        "$or": [{"status": {"$in": status_list}}],
        "$and": [{"$or": [{field: prov} for field in fields]}],
    }
    rows = list(
        mongo_store.get_db()[OPS_TASKS_COL]
        .find(filt, {"_id": 0})
        .sort("created_at", -1)
        .limit(max(1, min(int(limit), 500)))
    )
    skip = seen or set()
    return [r for r in rows if str(r.get("task_id") or "") not in skip]


def pending_admission_summary(
    tasks: list[dict[str, Any]],
    *,
    provider: str,
    ready: bool,
    not_ready_reason: str = "provider_not_ready",
    max_examples: int = 20,
) -> dict[str, Any]:
    reasons: dict[str, int] = {}
    examples: list[dict[str, Any]] = []
    for task in tasks:
        decision = claim_admission(task, provider=provider, ready=ready, not_ready_reason=not_ready_reason)
        reason = str(decision["reason"])
        reasons[reason] = reasons.get(reason, 0) + 1
        if len(examples) < max_examples and reason not in {"terminal_task", "different_assignee"}:
            examples.append({k: decision[k] for k in ("task_id", "provider", "status", "eligible", "reason")})
    return {"provider": provider, "inspected": len(tasks), "reasons": reasons, "examples": examples}
