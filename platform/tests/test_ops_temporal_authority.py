"""Temporal is lifecycle authority. These tests never hit a live cluster or paid CLI."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

from inneros_core_runtime.local_execution_plane import BRANCH_PATTERN, _validate_branch
from inneros_core_runtime.ops_headless_execution_policy import PAID_HEADLESS_PROVIDERS, headless_denial
from inneros_core_runtime.ops_temporal_authority import (
    push_stale_mongo_claims_to_temporal,
    reconcile_mongo_to_temporal_authority,
    temporal_awaiting_interactive_claim,
    temporal_holds_interactive_claim,
)
from inneros_core_runtime.ops_interactive_recovery import recover_expired_lease_interactive_ops_tasks


def test_meta_and_kiro_work_branches_are_allowed() -> None:
    assert BRANCH_PATTERN.match("meta/ops-60a0b513ff7b")
    assert BRANCH_PATTERN.match("kiro/ops-abc")
    assert BRANCH_PATTERN.match("dev-swarm/ops-internal")
    assert _validate_branch("meta/ops-60a0b513ff7b", require_work_branch=True) == "meta/ops-60a0b513ff7b"
    assert _validate_branch("kiro/ops-abc", require_work_branch=True) == "kiro/ops-abc"


def test_kiro_is_not_paid_headless_so_promo_credits_stay_parked() -> None:
    assert "kiro" not in PAID_HEADLESS_PROVIDERS
    assert (
        headless_denial(
            {
                "assignee": "kiro",
                "status": "awaiting_kiro_claim",
                "owner_authorized_at": "2026-12-29T00:00:00+00:00",
                "claim_token": "tok",
            },
            provider="kiro",
        )
        == "unsupported_paid_provider"
    )


def test_temporal_holds_claim_only_after_handoff_signal() -> None:
    waiting = {
        "checked": True,
        "is_running": True,
        "status": "awaiting_meta_claim",
        "phase": "awaiting_cursor_handoff",
    }
    live = {
        "checked": True,
        "is_running": True,
        "status": "claimed",
        "phase": "cursor_interactive",
        "last_heartbeat": {"last_progress": "lease extended 3600s"},
    }
    assert temporal_holds_interactive_claim(waiting) is False
    assert temporal_holds_interactive_claim(live) is True
    assert temporal_holds_interactive_claim({"checked": False}) is False


def test_expired_lease_is_not_reverted_when_temporal_still_holds_claim() -> None:
    task = {
        "task_id": "ops_fe9c467ba30f",
        "status": "claimed",
        "assignee": "cursor",
        "preferred_provider": "cursor",
        "execution_lane": "cursor_interactive",
        "claimed_by": "cursor",
        "claim_token": "test-claim-token",
        "lease_until": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    col = MagicMock()
    col.find.return_value.sort.return_value.limit.return_value = [task]
    db = MagicMock()
    db.__getitem__.return_value = col
    live = {
        "checked": True,
        "is_running": True,
        "status": "claimed",
        "phase": "cursor_interactive",
    }
    with (
        patch("raphiia_openai.mongo_store.get_db", return_value=db),
        patch("inneros_core_runtime.ops_interactive_recovery.mongo_store.get_db", return_value=db),
        patch(
            "inneros_core_runtime.ops_temporal_authority.query_workflow_authority",
            return_value=live,
        ),
    ):
        out = recover_expired_lease_interactive_ops_tasks()
    assert out["recovered"] == []
    assert out["skipped_temporal"] == [
        {
            "task_id": "ops_fe9c467ba30f",
            "status": "claimed",
            "skipped": "temporal_authority_live_claim",
            "temporal_phase": "cursor_interactive",
            "temporal_status": "claimed",
        }
    ]
    col.update_one.assert_not_called()


def test_reconcile_restores_mongo_awaiting_when_temporal_claimed() -> None:
    task = {
        "task_id": "ops_fe9c467ba30f",
        "status": "awaiting_cursor_claim",
        "assignee": "cursor",
        "revision": 27,
        "workflow_id": "ops_task:ops_fe9c467ba30f",
        "evidence": {"cursor_handoff": {"claim_token": "test-claim-token", "worktree": "/tmp/wt"}},
    }
    col = MagicMock()
    col.find.return_value.sort.return_value.limit.return_value = [task]
    col.update_one.return_value = MagicMock(matched_count=1)
    db = MagicMock()
    db.__getitem__.return_value = col
    live = {
        "checked": True,
        "is_running": True,
        "status": "claimed",
        "phase": "cursor_interactive",
        "cursor_handoff": {},
    }
    with patch("raphiia_openai.mongo_store.get_db", return_value=db):
        out = reconcile_mongo_to_temporal_authority(authority_fn=lambda _t: live)
    assert out["ok"] is True
    assert any(a.get("action") == "restored_claimed" for a in out["actions"])
    filt, doc = col.update_one.call_args.args
    assert filt == {"task_id": "ops_fe9c467ba30f", "revision": 27}
    assert doc["$set"]["status"] == "claimed"
    assert doc["$set"]["claim_token"] == "test-claim-token"


def test_reconcile_does_not_touch_muse_waiting_on_claim_signal() -> None:
    task = {
        "task_id": "ops_60a0b513ff7b",
        "status": "awaiting_meta_claim",
        "assignee": "meta",
        "revision": 23,
        "workflow_id": "ops_task:ops_60a0b513ff7b",
    }
    col = MagicMock()
    col.find.return_value.sort.return_value.limit.return_value = [task]
    db = MagicMock()
    db.__getitem__.return_value = col
    waiting = {
        "checked": True,
        "is_running": True,
        "status": "awaiting_meta_claim",
        "phase": "awaiting_cursor_handoff",
    }
    with patch("raphiia_openai.mongo_store.get_db", return_value=db):
        out = reconcile_mongo_to_temporal_authority(authority_fn=lambda _t: waiting)
    assert out["actions"][0]["action"] == "temporal_waiting_or_unchecked"
    col.update_one.assert_not_called()


def test_workflow_id_prefers_generation() -> None:
    from inneros_core_runtime.ops_temporal_authority import workflow_id_for_task

    assert (
        workflow_id_for_task(
            {"task_id": "ops_81e3668f90c6", "workflow_id": "ops_task:ops_81e3668f90c6", "workflow_generation": 1}
        )
        == "ops_task:ops_81e3668f90c6:g1"
    )


def test_claim_token_push_reopens_completed_workflow() -> None:
    from inneros_core_runtime.ops_temporal_authority import ensure_temporal_has_claim_token

    signals: list[str] = []

    def signal_then_complete(task, name, payload, *, workflow_id=None):
        signals.append(str(workflow_id or task.get("workflow_id") or ""))
        if len(signals) == 1:
            return {"ok": False, "error": "workflow execution already completed", "workflow_id": workflow_id}
        return {"ok": True, "signal": name, "workflow_id": workflow_id}

    with (
        patch(
            "inneros_core_runtime.durable_coordination_spine.ensure_task_workflow_then_signal",
            side_effect=signal_then_complete,
        ),
        patch(
            "inneros_core_runtime.durable_coordination_spine.signal_task_workflow",
            side_effect=lambda tid, name, payload, workflow_id=None: {
                "ok": True,
                "signal": name,
                "workflow_id": workflow_id,
            },
        ),
        patch(
            "inneros_core_runtime.ops_temporal_recovery.reopen_ops_temporal_execution",
            return_value={"ok": True, "workflow_id": "ops_task:ops_81e3668f90c6:g1"},
        ),
    ):
        out = ensure_temporal_has_claim_token(
            {"task_id": "ops_81e3668f90c6", "workflow_id": "ops_task:ops_81e3668f90c6", "claim_token": "tok"},
            claim_token="tok",
        )
    assert out["ok"] is True
    assert out["workflow_id"] == "ops_task:ops_81e3668f90c6:g1"


def test_reconcile_does_not_restore_execution_stop() -> None:
    task = {
        "task_id": "ops_444b08483101",
        "status": "claimed",
        "assignee": "cursor",
        "revision": 130,
        "execution_stop": True,
        "workflow_id": "ops_task:ops_444b08483101",
        "evidence": {"cursor_handoff": {"claim_token": "deadbeef", "worktree": "/tmp/wt"}},
    }
    col = MagicMock()
    col.find.return_value.sort.return_value.limit.return_value = [task]
    db = MagicMock()
    db.__getitem__.return_value = col
    live = {
        "checked": True,
        "is_running": True,
        "status": "claimed",
        "phase": "cursor_interactive",
        "cursor_handoff": {},
    }
    with patch("raphiia_openai.mongo_store.get_db", return_value=db):
        out = reconcile_mongo_to_temporal_authority(authority_fn=lambda _t: live)
    assert any(a.get("action") == "skip_execution_stop" for a in out["actions"])
    col.update_one.assert_not_called()


def test_chatgpt_canary_pushes_claim_when_mongo_verification_temporal_awaiting() -> None:
    waiting = {
        "checked": True,
        "is_running": True,
        "status": "awaiting_cursor_claim",
        "phase": "awaiting_cursor_handoff",
        "cursor_handoff": {"claim_token": None},
        "cursor_completion_submitted": True,
    }
    assert temporal_awaiting_interactive_claim(waiting) is True
    task = {
        "task_id": "ops_78d6a80fca99",
        "status": "verification",
        "claim_token": "test-claim-token-2",
        "workflow_id": "ops_task:ops_78d6a80fca99",
        "assignee": "cursor",
        "worktree": "/tmp/wt",
    }
    col = MagicMock()
    col.find.return_value.sort.return_value.limit.return_value = [task]
    db = MagicMock()
    db.__getitem__.return_value = col
    signals: list[tuple[str, str]] = []

    def signal_fn(_task, name, payload):
        signals.append((name, str((payload or {}).get("claim_token") or "")))
        return {"ok": True, "signal": name}

    with patch("raphiia_openai.mongo_store.get_db", return_value=db):
        out = push_stale_mongo_claims_to_temporal(
            authority_fn=lambda _t: waiting,
            signal_fn=signal_fn,
        )
    assert out["ok"] is True
    assert out["actions"][0]["action"] == "pushed_claim_handoff"
    assert signals == [("cursor_claim_handoff", "test-claim-token-2")]
    col.update_one.assert_not_called()
