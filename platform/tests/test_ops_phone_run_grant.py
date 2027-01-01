"""One phone approval buys one paid run: no silent block, no repeat, one notice."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest import mock

import mongomock
import pytest

from inneros_core_runtime import cursor_headless_dispatch as chd
from inneros_core_runtime import ops_durable_review_loop as odrl
from inneros_core_runtime import ops_execution_coherence as oec
from inneros_core_runtime import ops_headless_execution_policy as ohp
from inneros_core_runtime import ops_temporal_recovery as otr
from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime.ops_auto_claim_admission import claim_admission

APPROVED = "2027-01-01T01:14:38.041003+00:00"
LATER = "2027-01-01T05:00:00+00:00"


def _task(**over):
    task = {
        "task_id": "ops_phone",
        "status": "claimed",
        "assignee": "cursor",
        "claim_token": "tok",
        "owner_authorized_at": APPROVED,
        "owner_authorization_channel": "inneros_push",
        "execution_lane": "cursor_interactive",
        "payload": {},
    }
    task.update(over)
    return task


@pytest.mark.parametrize("provider", ["cursor", "codex", "antigravity"])
def test_phone_approval_allows_the_run(provider) -> None:
    task = _task(assignee=provider, execution_lane=f"{provider}_interactive")
    assert ohp.headless_denial(task, provider=provider) == ""


@pytest.mark.parametrize("channel", ["explicit", "owner_order", "owner_reassign_waiting", "autopilot_trust", ""])
def test_ide_or_agent_approval_never_starts_headless(channel) -> None:
    task = _task(owner_authorization_channel=channel, payload={"interaction_mode": "autonomous"})
    assert ohp.headless_denial(task, provider="cursor") == "interactive_lane"


def test_spent_approval_blocks_spawn_and_reclaim_but_not_its_own_worker() -> None:
    task = _task(headless_grant_consumed=APPROVED)
    assert ohp.headless_denial(task, provider="cursor") == ohp.OWNER_RUN_USED
    assert ohp.headless_denial(task, provider="cursor", check_budget=False) == ""
    waiting = _task(status="awaiting_cursor_claim", claim_token="", headless_grant_consumed=APPROVED)
    assert claim_admission(waiting, provider="cursor", ready=True)["reason"] == ohp.OWNER_RUN_USED


def test_run_from_before_the_marker_counts_as_spent() -> None:
    task = _task(headless_execution_finished_at="2027-01-01T01:17:34+00:00")
    assert ohp.headless_denial(task, provider="cursor") == ohp.OWNER_RUN_USED
    old_run = _task(headless_execution_finished_at="2026-12-30T01:17:34+00:00")
    assert ohp.headless_denial(old_run, provider="cursor") == ""


def test_agent_retry_does_not_mint_a_new_run() -> None:
    """AG-61 writes RETRY_AUTHORIZED and review_retry_authorized_at by itself."""
    task = _task(
        headless_grant_consumed=APPROVED,
        review_verdict="RETRY_AUTHORIZED",
        review_retry_authorized_at=LATER,
        payload={"review_retry_authorized_at": LATER},
    )
    assert ohp.headless_denial(task, provider="cursor") == ohp.OWNER_RUN_USED


def test_new_approval_runs_again_after_quota_stop() -> None:
    quota = "resource_provider_allowance_exhausted"
    task = _task(
        owner_authorized_at=LATER,
        headless_grant_consumed=APPROVED,
        headless_last_result={"error": quota},
    )
    assert ohp.headless_denial(task, provider="cursor") == ""
    waiting = {**task, "status": "awaiting_cursor_claim", "claim_token": "", "claim_error": quota}
    assert claim_admission(waiting, provider="cursor", ready=True)["eligible"] is True


def test_deploy_pause_still_wins_over_phone_approval() -> None:
    task = _task(execution_paused_for_deploy=True)
    assert ohp.headless_denial(task, provider="cursor")


def test_spawn_spends_the_approval_once(monkeypatch) -> None:
    from inneros_core_runtime import cursor_headless_lanes as lanes

    db = mongomock.MongoClient().db
    db[OPS_TASKS_COL].insert_one(_task())
    monkeypatch.setattr(chd.mongo_store, "get_db", lambda: db)
    monkeypatch.setattr(lanes, "is_ha_execution_node", lambda: True)
    monkeypatch.setattr(lanes, "hostname", lambda: "intel-test")
    monkeypatch.setattr(lanes, "node_role", lambda: "intel")
    monkeypatch.setattr(lanes, "available_slots", lambda: 4)
    monkeypatch.setenv("INNEROS_CURSOR_HEADLESS_EXECUTE", "1")
    launch = mock.Mock(return_value=(mock.Mock(returncode=1, stderr="no systemd", stdout=""), "unit"))
    monkeypatch.setattr(chd.hwr, "systemd_run_transient", launch)
    monkeypatch.setattr(chd.hwr, "resolve_headless_python", lambda **_: "python")
    assert chd.spawn_headless_execute("ops_phone")["error"] == "worker_spawn_failed"
    row = db[OPS_TASKS_COL].find_one({"task_id": "ops_phone"})
    assert row["headless_grant_consumed"] == APPROVED
    assert chd.spawn_headless_execute("ops_phone", force_retry=True)["error"] == ohp.OWNER_RUN_USED
    assert launch.call_count == 1


@pytest.mark.parametrize(
    "over,stopped",
    [
        ({"status": "failed"}, True),
        ({"status": "awaiting_cursor_claim"}, True),
        ({"status": "in_progress", "headless_execution_started_at": "x"}, False),
        ({"status": "in_progress", "headless_execution_started_at": "x", "headless_execution_finished_at": "y"}, True),
        ({"status": "in_progress", "headless_execution_started_at": "x", "_age": 50}, True),
        ({"status": "failed", "headless_last_result": {"completion_submitted": True}}, False),
        ({"status": "changes_required"}, False),
        ({"status": "verification"}, False),
        ({"status": "failed", "headless_stop_notified_grant": APPROVED}, False),
        ({"status": "failed", "headless_grant_consumed": None}, False),
    ],
)
def test_when_a_phone_run_counts_as_stopped(over, stopped) -> None:
    over = dict(over)
    now = datetime(2027, 1, 1, 6, tzinfo=timezone.utc)
    spent = (now - timedelta(minutes=over.pop("_age", 5))).isoformat()
    task = _task(**{"headless_grant_consumed": APPROVED, "headless_grant_consumed_at": spent, **over})
    assert oec.phone_run_stopped(task, now=now) is stopped


def test_owner_is_told_once_and_retried_if_the_notice_fails(monkeypatch) -> None:
    from inneros_core_runtime.notifications import inneros_owner_lifecycle as life

    db = mongomock.MongoClient().db
    db[OPS_TASKS_COL].insert_one(
        _task(
            status="failed",
            headless_grant_consumed=APPROVED,
            headless_grant_consumed_at=APPROVED,
            headless_last_result={"error": "resource_provider_allowance_exhausted"},
        )
    )
    send = mock.Mock(return_value={"publish_ok": False})
    monkeypatch.setattr(life, "notify_lifecycle", send)
    assert oec.notify_stopped_phone_runs(db=db)["failed"] == ["ops_phone"]
    send.return_value = {"publish_ok": True}
    assert oec.notify_stopped_phone_runs(db=db)["notified"] == ["ops_phone"]
    assert oec.notify_stopped_phone_runs(db=db)["notified"] == []
    assert "resource_provider_allowance_exhausted" in send.call_args.kwargs["detail"]


@pytest.mark.parametrize("scope,grants", [("inneros_push", True), ("review_retry", False)])
def test_only_a_phone_retry_grants_another_run(monkeypatch, scope, grants) -> None:
    from inneros_core_runtime import durable_coordination_spine as spine
    from inneros_core_runtime import ops_owner_decision_registry as oodr

    db = mongomock.MongoClient().db
    db[OPS_TASKS_COL].insert_one(
        _task(
            status="changes_required",
            revision=7,
            headless_grant_consumed=APPROVED,
            headless_execution_started_at=APPROVED,
            headless_last_result={"completion_submitted": True},
            resource_guard={"attempts": 1, "last_outcome": "success"},
        )
    )
    monkeypatch.setattr(odrl.mongo_store, "get_db", lambda: db)
    monkeypatch.setattr(oodr, "consume_decision", lambda **_: {"ok": True})
    monkeypatch.setattr(spine, "signal_task_workflow", lambda *a, **k: {"ok": True})
    out = odrl.authorize_review_retry(
        "ops_phone", owner_actor="RAFAEL", decision_id="n1", idempotency_key="k1", scope=scope
    )
    assert out["ok"] is True
    row = db[OPS_TASKS_COL].find_one({"task_id": "ops_phone"}, {"_id": 0})
    assert (ohp.headless_denial(row, provider="cursor") == "") is grants


def test_live_ide_claim_reopens_temporal_as_in_progress(monkeypatch) -> None:
    """g1 and g2 of ops_eefde died at once because Mongo still said failed."""
    from inneros_core_runtime import durable_coordination_spine as spine

    db = mongomock.MongoClient().db
    db[OPS_TASKS_COL].insert_one(
        _task(
            status="failed",
            do_not_auto_dispatch=True,
            owner_authorization_channel="explicit",
            workflow_id="ops_task:ops_phone",
            verification_error="old",
        )
    )
    monkeypatch.setattr(otr.mongo_store, "get_db", lambda: db)

    async def _terminal(workflow_id):
        return {"ok": True, "workflow_id": workflow_id, "status": "COMPLETED", "terminal": True}

    started = mock.Mock(return_value={"ok": True, "run_id": "r1"})
    signalled = mock.Mock(return_value={"ok": True})
    monkeypatch.setattr(otr, "_describe_workflow", _terminal)
    monkeypatch.setattr(otr, "_publish_task_event", mock.Mock())
    monkeypatch.setattr(spine, "start_task_workflow", started)
    monkeypatch.setattr(spine, "signal_task_workflow", signalled)
    out = otr.reopen_ops_temporal_execution("ops_phone", reason="test", actor="cursor")
    assert out["ok"] is True, out
    assert started.call_args.args[0]["status"] == "in_progress"
    assert signalled.call_args.kwargs["workflow_id"] == "ops_task:ops_phone:g1"
    row = db[OPS_TASKS_COL].find_one({"task_id": "ops_phone"})
    assert row["status"] == "in_progress"
    assert "verification_error" not in row
