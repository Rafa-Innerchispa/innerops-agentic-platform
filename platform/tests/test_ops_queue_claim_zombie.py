"""Cola de órdenes: claim IDE no es zombie; Temporal missing se arranca."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from inneros_core_runtime import durable_coordination_spine as spine
from inneros_core_runtime import ops_headless_zombie_reconciler as ohz


def _future() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()


def _past() -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()


def _cursor_ide_in_progress(**over):
    task = {
        "task_id": "ops_444b08483101",
        "status": "in_progress",
        "assignee": "cursor",
        "claimed_by": "cursor",
        "claim_token": "test-claim-token",
        "lease_until": _future(),
        "execution_lane": "cursor_interactive",
        "runner": "cursor_interactive",
        "do_not_auto_dispatch": True,
        "worktree": "/tmp/wt",
    }
    task.update(over)
    return task


def test_cursor_ide_in_progress_with_lease_is_not_zombie() -> None:
    assert ohz._is_zombie(_cursor_ide_in_progress()) == (False, "")


def test_claimed_ide_with_lease_is_not_zombie() -> None:
    assert ohz._is_zombie(_cursor_ide_in_progress(status="claimed")) == (False, "")


def test_codex_interactive_in_progress_not_zombie() -> None:
    task = _cursor_ide_in_progress(
        assignee="codex",
        claimed_by="codex",
        execution_lane="codex_interactive",
        runner="codex_interactive",
        task_id="ops_bc3da7f6642e",
    )
    assert ohz._is_zombie(task) == (False, "")


def test_do_not_auto_dispatch_without_interactive_lane_still_protected() -> None:
    task = _cursor_ide_in_progress(execution_lane="cursor", runner="cursor")
    assert ohz._is_zombie(task) == (False, "")


def test_frozen_spawn_error_is_not_zombie() -> None:
    task = _cursor_ide_in_progress(
        headless_spawn_last={"ok": False, "error": "execution_automation_frozen"}
    )
    assert ohz._is_zombie(task) == (False, "")


def test_headless_in_progress_without_lease_or_pid_is_zombie() -> None:
    task = {
        "task_id": "ops_headless",
        "status": "in_progress",
        "assignee": "cursor",
        "claimed_by": "cursor",
        "execution_lane": "local_dev_swarm",
        "do_not_auto_dispatch": False,
    }
    is_z, reason = ohz._is_zombie(task)
    assert is_z is True
    assert reason == "in_progress_without_executor"


def test_live_lease_without_pid_is_not_without_executor() -> None:
    task = {
        "task_id": "ops_lease",
        "status": "in_progress",
        "assignee": "cursor",
        "claimed_by": "cursor",
        "claim_token": "abc123",
        "lease_until": _future(),
        "execution_lane": "local_dev_swarm",
        "do_not_auto_dispatch": False,
    }
    assert ohz._is_zombie(task) == (False, "")


def test_dead_headless_pid_still_zombie() -> None:
    task = {
        "task_id": "ops_headless_dead",
        "status": "in_progress",
        "assignee": "cursor",
        "claimed_by": "cursor",
        "execution_lane": "local_dev_swarm",
        "do_not_auto_dispatch": False,
        "headless_execution_pid": 999999001,
    }
    with patch.object(ohz, "_pid_alive", return_value=False):
        is_z, reason = ohz._is_zombie(task)
    assert is_z is True
    assert reason == "dead_headless_pid"


def test_stale_headless_pid_does_not_kill_live_ide_claim() -> None:
    task = _cursor_ide_in_progress(headless_execution_pid=999999001)
    with patch.object(ohz, "_pid_alive", return_value=False):
        assert ohz._is_zombie(task) == (False, "")


def test_headless_finished_stuck_still_zombie() -> None:
    task = {
        "task_id": "ops_finished",
        "status": "in_progress",
        "assignee": "cursor",
        "claimed_by": "cursor",
        "execution_lane": "local_dev_swarm",
        "do_not_auto_dispatch": False,
        "headless_execution_finished_at": "2026-12-28T00:00:00+00:00",
        "headless_last_result": {"completion_submitted": False},
    }
    is_z, reason = ohz._is_zombie(task)
    assert is_z is True
    assert reason == "headless_finished_status_stuck"


def test_finished_at_leftover_does_not_kill_live_ide_claim() -> None:
    task = _cursor_ide_in_progress(
        headless_execution_finished_at="2026-12-28T00:00:00+00:00",
        headless_last_result={"completion_submitted": False},
    )
    assert ohz._is_zombie(task) == (False, "")
    assert ohz.is_protected_interactive_claim(task) is True


def test_verification_never_zombie() -> None:
    assert ohz._is_zombie(_cursor_ide_in_progress(status="verification")) == (False, "")


def test_worker_spawn_failed_is_zombie() -> None:
    task = {
        "task_id": "ops_spawn",
        "status": "in_progress",
        "assignee": "cursor",
        "claimed_by": "cursor",
        "execution_lane": "local_dev_swarm",
        "headless_spawn_last": {"ok": False, "error": "worker_spawn_failed"},
    }
    is_z, reason = ohz._is_zombie(task)
    assert is_z is True
    assert reason == "worker_spawn_failed"


def test_expired_interactive_lease_is_not_headless_zombie() -> None:
    """Expired IDE lease is recovered by lease recovery, not headless respawn."""
    task = _cursor_ide_in_progress(lease_until=_past())
    assert ohz._is_zombie(task) == (False, "")


def test_ensure_workflow_starts_when_signal_missing() -> None:
    task = {"task_id": "ops_444b08483101", "workflow_id": "ops_task:ops_444b08483101"}
    missing = {
        "ok": False,
        "error": "workflow not found for ID: ops_task:ops_444b08483101",
        "task_id": "ops_444b08483101",
    }
    started = {"ok": True, "workflow_id": "ops_task:ops_444b08483101"}
    signaled = {"ok": True, "signal": "cursor_claim_handoff"}
    with (
        patch.object(spine, "signal_task_workflow", side_effect=[missing, signaled]) as sig,
        patch.object(spine, "start_task_workflow", return_value=started) as start,
    ):
        out = spine.ensure_task_workflow_then_signal(
            task, "cursor_claim_handoff", {"claim_token": "x"}
        )
    assert out.get("ok") is True
    assert out.get("workflow_started") is True
    start.assert_called_once()
    assert sig.call_count == 2


def test_json_safe_task_strips_objectid() -> None:
    class FakeObjectId:
        def __str__(self) -> str:
            return "abc123objectid"

    raw = {
        "_id": FakeObjectId(),
        "task_id": "ops_444b08483101",
        "nested": {"oid": FakeObjectId()},
    }
    safe = spine.json_safe_task(raw)
    assert "_id" not in safe
    assert safe["task_id"] == "ops_444b08483101"
    assert safe["nested"]["oid"] == "abc123objectid"
    json.dumps(safe)


def test_ensure_workflow_does_not_start_on_other_errors() -> None:
    task = {"task_id": "ops_x"}
    fail = {"ok": False, "error": "connection refused"}
    with (
        patch.object(spine, "signal_task_workflow", return_value=fail),
        patch.object(spine, "start_task_workflow") as start,
    ):
        out = spine.ensure_task_workflow_then_signal(task, "cursor_claim_handoff", {})
    assert out.get("ok") is False
    start.assert_not_called()
