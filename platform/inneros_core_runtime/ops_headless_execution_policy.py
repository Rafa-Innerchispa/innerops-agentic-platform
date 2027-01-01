"""Fail-closed paid headless admission for Cursor, Codex, Antigravity, Gemini, and future IDE agents."""
from __future__ import annotations

from typing import Any

PAID_HEADLESS_PROVIDERS = frozenset({"cursor", "codex", "antigravity", "gemini"})
# A task parked in awaiting_<provider>_claim is an approved task waiting for its
# runner, which is precisely what a headless spawn is for. Leaving it out made
# every such task "not executable" while the admission layer called it eligible,
# so the autopilot re-claimed and released it indefinitely.
EXECUTABLE_STATUSES = frozenset({"claimed", "in_progress", "running"})
MAX_AUTOMATIC_DISPATCHES = 3
# Channels where the owner answers away from an IDE. One approval there buys one
# paid run; approvals typed inside an IDE session never start headless.
PHONE_APPROVAL_CHANNELS = frozenset({"inneros_push", "whatsapp", "alexa", "pwa", "telegram", "ha"})
OWNER_RUN_USED = "owner_run_already_used"


def owner_run_grant(task: dict[str, Any]) -> str:
    """Identity of the owner's latest phone approval, or "" when there is none.

    review_retry_authorized_at is deliberately ignored: AG-61 writes it too, and
    an agent must not be able to mint a new paid run.
    """
    grants = [str(task.get("owner_retry_grant_at") or "").strip()]
    if str(task.get("owner_authorization_channel") or "").strip().lower() in PHONE_APPROVAL_CHANNELS:
        grants.append(str(task.get("owner_authorized_at") or "").strip())
    return max(grants)


def owner_run_used(task: dict[str, Any]) -> bool:
    grant = owner_run_grant(task)
    if not grant:
        return False
    spent = str(task.get("headless_grant_consumed") or "")
    if spent:
        return spent == grant
    # Runs older than this marker: an execution after the approval already used it.
    return any(
        str(task.get(key) or "") > grant
        for key in ("headless_execution_started_at", "headless_execution_finished_at")
    )


def owner_run_reservation(task: dict[str, Any], *, now: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Mongo (filter, $set) fragments that spend the approval atomically with the spawn."""
    grant = owner_run_grant(task)
    if not grant:
        return {}, {}
    return (
        {"headless_grant_consumed": {"$ne": grant}},
        {"headless_grant_consumed": grant, "headless_grant_consumed_at": now},
    )


def _awaiting_provider_claim(status: str, provider: str) -> bool:
    """True when the status is the provider-specific waiting state."""
    st = (status or "").strip().lower()
    prov = (provider or "").strip().lower()
    if not st.startswith("awaiting_") or not st.endswith("_claim"):
        return False
    if not prov:
        return True
    return st == f"awaiting_{prov}_claim"


def _payload(task: dict[str, Any]) -> dict[str, Any]:
    raw = task.get("payload")
    return raw if isinstance(raw, dict) else {}


def task_provider(task: dict[str, Any]) -> str:
    return str(task.get("assignee") or task.get("assigned_to") or "").strip().lower()


def headless_denial(
    task: dict[str, Any],
    *,
    provider: str | None = None,
    check_budget: bool = True,
) -> str:
    """Empty string means allowed; otherwise machine-readable denial reason."""
    from inneros_core_runtime import ops_deploy_execution_pause as odep

    if odep.execution_automation_frozen(task):
        return "execution_automation_frozen"
    payload = _payload(task)
    expected = (provider or task_provider(task)).strip().lower()
    if not expected:
        return "provider_required"
    if expected not in PAID_HEADLESS_PROVIDERS:
        return "unsupported_paid_provider"
    status = str(task.get("status") or "").lower()
    if status not in EXECUTABLE_STATUSES and not _awaiting_provider_claim(status, expected):
        return "task_not_executable"
    if task.get("superseded_by"):
        return "task_superseded"
    grant = owner_run_grant(task)
    unlocked = odep.owner_autonomous_dispatch_unlocked(task) or bool(grant)
    if not unlocked:
        if task.get("do_not_auto_dispatch") or payload.get("do_not_auto_dispatch"):
            return "manual_dispatch_only"
    if task.get("execution_paused_for_deploy") or payload.get("execution_paused_for_deploy"):
        return "execution_paused_for_deploy"
    if task.get("execution_stop"):
        return "owner_stopped_execution"
    interactive = any(
        "interactive" in str(source.get("execution_lane") or "").lower()
        for source in (task, payload)
    )
    if interactive and expected in {
        "cursor",
        "codex",
        "antigravity",
        "gemini",
        "chatgpt",
        "kiro",
    }:
        if not payload.get("allow_paid_headless") and not grant:
            return "interactive_lane"
    if interactive and not unlocked:
        return "interactive_lane"
    # check_budget=False is the worker re-checking the run that spent the grant.
    if check_budget and owner_run_used(task):
        return OWNER_RUN_USED
    if task_provider(task) != expected:
        return "different_assignee"
    if expected in PAID_HEADLESS_PROVIDERS:
        if not task.get("claim_token") or not task.get("owner_authorized_at"):
            return "authorization_or_claim_missing"
    if str(task.get("review_verdict") or "").upper() == "RETRY_AUTHORIZED":
        return ""
    payload_retry = payload.get("review_retry_authorized_at")
    if payload_retry and str(task.get("status") or "").lower() in {"claimed", "in_progress", "running"}:
        return ""
    last = task.get("headless_last_result") or {}
    if last.get("completion_submitted") or last.get("completion_policy_blocked"):
        return "awaiting_completion_verification"
    last_err = str(last.get("error") or task.get("claim_error") or "")
    # A new phone approval is the owner's answer to the previous stop.
    if not grant and last_err in {
        "resource_provider_allowance_exhausted",
        "resource_budget_exhausted_or_execution_active",
        "credit_guard_max_attempts",
        "worktree_contamination_preflight_failed",
    }:
        return last_err
    if check_budget:
        try:
            attempts = int(task.get("headless_dispatch_attempts") or 0)
        except (ValueError, TypeError):
            return "invalid_dispatch_budget"
        if attempts < 0 or attempts >= MAX_AUTOMATIC_DISPATCHES:
            return "headless_dispatch_budget_exhausted"
    guard = task.get("resource_guard") or {}
    if guard.get("last_outcome") == "success":
        return "resource_success_already_submitted"
    if guard.get("stop_reason"):
        return "resource_guard_stopped"
    try:
        attempts = int(guard.get("attempts") or 0)
    except (ValueError, TypeError):
        return "invalid_resource_guard"
    from inneros_core_runtime.execution_resource_guard import MAX_EXECUTIONS

    if attempts >= MAX_EXECUTIONS:
        return "resource_execution_budget_exhausted"
    return ""
