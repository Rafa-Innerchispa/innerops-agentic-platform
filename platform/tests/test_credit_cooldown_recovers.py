"""A credit cooldown must actually end.

pause_patch_after_failure recorded credit_pause_until and incremented the attempt
counter, but preflight only ever checked pause_until in the future. Once the
pause expired the counter still equalled the cap, so bounded_attempt_budget_
exhausted blocked the task permanently: the 60-minute retry window was decorative
and a single transient failure retired the work forever.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from inneros_core_runtime import ops_credit_guard as ocg


def _iso(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) + delta).isoformat()


def _task(**over):
    base = {
        "task_id": "ops_test",
        "status": "in_progress",
        "assignee": "antigravity",
        "owner_authorized_at": _iso(timedelta(days=-1)),
        "claim_token": "tok",
        "payload": {},
    }
    base.update(over)
    return base


def test_active_cooldown_still_blocks() -> None:
    task = _task(
        bounded_model_attempts=1,
        credit_pause_until=_iso(timedelta(minutes=30)),
        payload={"credit_pause_until": _iso(timedelta(minutes=30))},
    )
    res = ocg.preflight_bounded_execution(task)
    assert res["allowed"] is False
    assert res["error"] == "credit_pause_active"


def test_expired_cooldown_restores_an_attempt() -> None:
    """The whole point of a cooldown: after it ends, work may resume."""
    task = _task(
        bounded_model_attempts=1,
        credit_pause_until=_iso(timedelta(minutes=-5)),
        payload={"credit_pause_until": _iso(timedelta(minutes=-5))},
    )
    res = ocg.preflight_bounded_execution(task)
    assert res["allowed"] is True, (
        "an expired cooldown must not leave the task permanently blocked"
    )
    assert res["bounded_model_attempts"] == 0


def test_exhausted_without_cooldown_stays_blocked() -> None:
    """No cooldown means no free retry: the spend ceiling is still enforced."""
    task = _task(bounded_model_attempts=1, payload={})
    res = ocg.preflight_bounded_execution(task)
    assert res["allowed"] is False
    assert res["error"] == "bounded_attempt_budget_exhausted"


def test_pause_patch_sets_a_finite_cooldown() -> None:
    """A failure must schedule its own recovery, not just stop."""
    patch = ocg.pause_patch_after_failure(_task(), error_code="bounded_failed")
    assert patch["credit_pause_until"]
    assert patch["bounded_model_attempts"] == 1
    assert patch["payload"]["credit_pause_until"] == patch["credit_pause_until"]
