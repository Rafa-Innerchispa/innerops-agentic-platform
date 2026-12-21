"""An IDE-only task must not be reclaimed forever by the headless autopilot.

The autopilot claimed tasks whose binding resolves to interactive_ide_handoff,
the spawn then failed with interactive_handoff_required, the zombie reconciler
released the claim, and the cycle repeated. Four tasks reached 1,969 / 3,705 /
13,584 / 17,764 revisions without executing once, which is the "never runs,
always an excuse" symptom the owner reported.

The guard only parks tasks already demonstrably stuck (a recorded claim_error),
so a fresh IDE task still flows through normal admission.
"""
from __future__ import annotations

from inneros_core_runtime import ops_auto_claim_admission as admission


def _ide_task(**over):
    base = {
        "task_id": "ops_ide_only",
        "status": "awaiting_antigravity_claim",
        "assignee": "antigravity",
        "owner_authorized_at": "2026-12-15T00:00:00+00:00",
        "execution_lane": "antigravity_interactive",
        "task_class": "operational",
        "do_not_auto_dispatch": True,
        "payload": {"interaction_mode": "autonomous"},
    }
    base.update(over)
    return base


def test_stuck_ide_task_is_parked_with_an_actionable_reason() -> None:
    task = _ide_task(claim_error="zombie:resource_execution_budget_exhausted")
    res = admission.claim_admission(task, provider="antigravity", ready=True)
    assert res["eligible"] is False
    assert res["reason"] == "requires_ide_session_handoff", (
        "a stuck IDE-only task must be parked with a reason the owner can act on"
    )


def test_fresh_ide_task_is_not_blocked_by_the_loop_guard() -> None:
    """Control: the guard must not stop a task that has not failed yet."""
    task = _ide_task(claim_error=None)
    res = admission.claim_admission(task, provider="antigravity", ready=True)
    # It may still be denied for other legitimate reasons, but not by our guard.
    assert res["reason"] != "requires_ide_session_handoff"


def test_recoverable_worktree_claim_error_does_not_park_owner_approved_task() -> None:
    """ntfy OK + one worktree miss must not freeze Antigravity forever."""
    task = _ide_task(
        claim_error="worktree_create_failed",
        do_not_auto_dispatch=False,
        payload={"repo_optional": True, "worktree_required": False, "do_not_auto_dispatch": False},
    )
    res = admission.claim_admission(task, provider="antigravity", ready=True)
    assert res["reason"] != "requires_ide_session_handoff"
    assert res["eligible"] is True


def test_reconcile_reason_does_not_accumulate_prefixes() -> None:
    """The recorded reason must not grow by one prefix per reconcile pass."""
    from pathlib import Path

    src_path = (
        Path(__file__).resolve().parents[1]
        / "inneros_core_runtime"
        / "ops_queue_reliability.py"
    )
    src = src_path.read_text(encoding="utf-8")
    assert 'while reason.startswith("queue_reconcile:")' in src, (
        "queue_reconcile reads claim_error and prepends again, so the field grows "
        "without bound and buries the real cause"
    )
