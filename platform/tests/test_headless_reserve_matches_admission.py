"""An owner-approved task must be reservable, not just admissible.

The autopilot looped forever on ops_4b3d6e3ddade because two layers disagreed:
ops_auto_claim_admission accepted the task (owner_authorized_at lifted the
manual-dispatch default) while the Mongo reserve filter demanded
do_not_auto_dispatch != True unconditionally and ignored the awaiting_*_claim
status. Admission said yes, spawn said no, the task was re-claimed and released
on every tick, and its revision counter climbed into the tens of thousands.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

DISPATCHERS = (
    "ops_paid_headless_dispatch_core.py",
    "cursor_headless_dispatch.py",
)


def _source(name: str) -> str:
    path = Path(__file__).resolve().parents[1] / "inneros_core_runtime" / name
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("module", DISPATCHERS)
def test_reserve_filter_honours_owner_unlock(module: str) -> None:
    """do_not_auto_dispatch may only gate the filter when the owner has not unlocked."""
    src = _source(module)
    assert "_odep.owner_autonomous_dispatch_unlocked(task)" in src, (
        f"{module} denies manual-dispatch tasks without asking whether the owner unlocked them; "
        "that is the contradiction that stranded approved work"
    )


@pytest.mark.parametrize("module", DISPATCHERS)
def test_reserve_filter_accepts_awaiting_provider_claim(module: str) -> None:
    """The state an approved task actually waits in must be claimable."""
    src = _source(module)
    assert "awaiting_" in src, (
        f"{module} cannot reserve a task parked in awaiting_<provider>_claim"
    )


def test_paid_dispatcher_builds_awaiting_status_from_provider() -> None:
    src = _source("ops_paid_headless_dispatch_core.py")
    assert 'f"awaiting_{prov}_claim"' in src, (
        "the paid dispatcher must derive the waiting state from the provider under reservation"
    )


@pytest.mark.parametrize("module", DISPATCHERS)
def test_do_not_auto_dispatch_is_not_unconditional(module: str) -> None:
    """A bare, unguarded do_not_auto_dispatch clause in the filter is the regression."""
    src = _source(module)
    guard = "if not _odep.owner_autonomous_dispatch_unlocked(task):"
    assert guard in src, f"{module} lost the owner-unlock guard"
    # Every do_not_auto_dispatch mention must sit inside the guarded block.
    idx = src.index(guard)
    for match in re.finditer(r'"do_not_auto_dispatch"', src):
        assert match.start() > idx, (
            f"{module} applies do_not_auto_dispatch outside the owner-unlock guard"
        )


def test_policy_admits_awaiting_provider_claim() -> None:
    """headless_denial must not call an approved, waiting task unexecutable."""
    from inneros_core_runtime.ops_headless_execution_policy import (
        _awaiting_provider_claim,
        headless_denial,
    )

    assert _awaiting_provider_claim("awaiting_antigravity_claim", "antigravity")
    assert _awaiting_provider_claim("awaiting_cursor_claim", "cursor")
    assert not _awaiting_provider_claim("awaiting_cursor_claim", "antigravity")
    assert not _awaiting_provider_claim("queued", "cursor")
    assert not _awaiting_provider_claim("awaiting_deploy_approval", "cursor")

    task = {
        "task_id": "t",
        "assignee": "antigravity",
        "status": "awaiting_antigravity_claim",
        "claim_token": "tok",
        "owner_authorized_at": "2026-12-15T00:00:00+00:00",
        "payload": {"interaction_mode": "autonomous"},
    }
    assert headless_denial(task, provider="antigravity") == "", (
        "an approved task waiting for its provider must be spawnable"
    )


def test_policy_still_rejects_foreign_waiting_state() -> None:
    """The exemption must stay provider-specific, not a blanket allow."""
    from inneros_core_runtime.ops_headless_execution_policy import headless_denial

    task = {
        "task_id": "t",
        "assignee": "antigravity",
        "status": "awaiting_cursor_claim",
        "claim_token": "tok",
        "owner_authorized_at": "2026-12-15T00:00:00+00:00",
        "payload": {"interaction_mode": "autonomous"},
    }
    assert headless_denial(task, provider="antigravity") == "task_not_executable"


def test_resource_guard_honours_owner_unlock() -> None:
    """The resource guard must not deny an owner-approved task on do_not_auto_dispatch.

    This was the fourth layer to disagree: the spawn succeeded, the executor
    started, and reserve() immediately failed with
    resource_budget_exhausted_or_execution_active because the guard still
    demanded do_not_auto_dispatch != True. The zombie reconciler then released
    the claim, so the task looped again with a new failure mode.
    """
    src = _source("execution_resource_guard.py")
    assert "_odep.owner_autonomous_dispatch_unlocked(task)" in src, (
        "execution_resource_guard denies manual-dispatch tasks without asking "
        "whether the owner unlocked them"
    )
    # The reservation query is the one that decides whether execution may start.
    query_start = src.index("query = {")
    guard = src.index("if not _odep.owner_autonomous_dispatch_unlocked(task):")
    assert guard > query_start, (
        "the owner-unlock guard must be applied to the reservation query"
    )
    # Between query construction and the guard, do_not_auto_dispatch must not appear.
    between = src[query_start:guard]
    assert '"do_not_auto_dispatch"' not in between, (
        "the reservation query still hard-codes do_not_auto_dispatch, denying "
        "tasks the owner has already approved"
    )
