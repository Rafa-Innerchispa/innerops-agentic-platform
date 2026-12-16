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
    if not odep.owner_autonomous_dispatch_unlocked(task):
        if task.get("do_not_auto_dispatch") or payload.get("do_not_auto_dispatch"):
            return "manual_dispatch_only"
    if task.get("execution_paused_for_deploy") or payload.get("execution_paused_for_deploy"):
        return "execution_paused_for_deploy"
    if task.get("execution_stop"):
        return "owner_stopped_execution"
    from inneros_core_runtime import ops_dispatch_policy as odp

    _ide_headless = getattr(odp, "ide_headless_automation_requested", None)
    _assignee_fn = getattr(odp, "task_assignee", None)
    if callable(_assignee_fn):
        _assignee = _assignee_fn(task)
    else:
        _assignee = str(
            task.get("assignee") or task.get("assigned_to") or task.get("preferred_provider") or ""
        ).strip().lower()
    _headless_opt_in = bool(_ide_headless(task, _assignee)) if callable(_ide_headless) else False

    # Interactive lanes default to IDE handoff unless owner unlocked autonomous dispatch
    # or explicitly opted into IDE headless execution.
    if not odep.owner_autonomous_dispatch_unlocked(task):
        if not _headless_opt_in and any(
            "interactive" in str(source.get("execution_lane") or "").lower()
            for source in (task, payload)
        ):
            return "interactive_lane"
    if task_provider(task) != expected:
        return "different_assignee"
    if expected in PAID_HEADLESS_PROVIDERS:
        if not task.get("claim_token") or not task.get("owner_authorized_at"):
            return "authorization_or_claim_missing"
    last = task.get("headless_last_result") or {}
    if last.get("completion_submitted") or last.get("completion_policy_blocked"):
        return "awaiting_completion_verification"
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
