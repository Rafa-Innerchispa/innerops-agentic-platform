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
    try:
        from inneros_core_runtime.ops_canary_fence import should_fence_synthetic_canary

        fence, fence_reason = should_fence_synthetic_canary(task)
        if fence:
            return denied(fence_reason)
    except Exception:
        pass
    if status in PAUSED:
        return denied("execution_paused_awaiting_owner")
    from inneros_core_runtime import ops_deploy_execution_pause as odep
    from inneros_core_runtime.ops_headless_execution_policy import (
        OWNER_RUN_USED,
        PAID_HEADLESS_PROVIDERS,
        headless_denial,
        owner_run_grant,
        owner_run_used,
    )
    from inneros_core_runtime.ops_local_execution_policy import local_execution_denial

    manual_only = bool(task.get("do_not_auto_dispatch")) or bool(payload.get("do_not_auto_dispatch"))
    if manual_only and not odep.owner_autonomous_dispatch_unlocked(task):
        return denied("manual_dispatch_only")

    if odep.execution_automation_frozen(task):
        return denied("execution_automation_frozen")
    if task.get("execution_stop") or task.get("superseded_by"):
        return denied("task_stopped_or_superseded")
    # Without this the autopilot would re-claim a spent approval, fail to spawn
    # and release it on every tick.
    if target in PAID_HEADLESS_PROVIDERS and owner_run_used(task):
        return denied(OWNER_RUN_USED)
    local_block = local_execution_denial(task, provider=target)
    if local_block:
        return denied(local_block)
    # A task whose binding resolves to the interactive IDE handoff can only be
    # executed inside a real Cursor/Antigravity/Codex session. The headless
    # autopilot used to claim it anyway, the spawn failed with
    # interactive_handoff_required, the zombie reconciler released the claim, and
    # the cycle repeated forever: four tasks reached 1,969 to 17,764 revisions
    # without executing once.
    #
    # Park ONLY non-recoverable loop errors. A one-shot plumbing failure such as
    # worktree_create_failed / repo_not_allowlisted on a repo-optional
    # operational task must not permanently deny owner-approved auto-claim
    # (that is exactly how DMX Antigravity tests stayed forever after ntfy OK).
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
    _always_park_claim_errors = frozenset(
        {
            "resource_provider_allowance_exhausted",
            "resource_budget_exhausted_or_execution_active",
            "credit_guard_max_attempts",
            "worktree_contamination_preflight_failed",
            "execution_binding_unresolved",
            "missing_repo_binding",
            "zombie:resource_provider_allowance_exhausted",
        }
    )
    claim_err = str(task.get("claim_error") or "").strip()
    if claim_err:
        err_norm = claim_err
        while err_norm.startswith("queue_reconcile:"):
            err_norm = err_norm[len("queue_reconcile:") :].strip()
        _binding_errors = {"execution_binding_unresolved", "missing_repo_binding"}
        if err_norm in _always_park_claim_errors and (
            err_norm in _binding_errors or not owner_run_grant(task)
        ):
            return denied(err_norm)
        if err_norm in _park_claim_errors or err_norm.startswith("zombie:"):
            try:
                from inneros_core_runtime import execution_binding as _eb

                binding = _eb.resolve_execution_binding(task)
                if str(binding.get("runner") or "") == _eb.INTERACTIVE_IDE_RUNNER:
                    return denied("requires_ide_session_handoff")
            except Exception:
                pass
    if target in PAID_HEADLESS_PROVIDERS and status in ACTIVE:
        paid_block = headless_denial(task, provider=target, check_budget=True)
        if paid_block:
            return denied(paid_block)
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
