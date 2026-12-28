from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from inneros_core_runtime.ops_auto_claim_admission import claim_admission
from inneros_core_runtime.ops_canary_fence import (
    fence_synthetic_canary,
    should_fence_synthetic_canary,
)
from inneros_core_runtime.ops_interactive_recovery import (
    external_repair_may_auto_claim,
    recover_expired_lease_interactive_ops_tasks,
)


def _canary(**over):
    task = {
        "task_id": "ops_92a354358fca",
        "status": "in_progress",
        "assignee": "cursor",
        "preferred_provider": "cursor",
        "execution_lane": "cursor_interactive",
        "revision": 80,
        "created_at": (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat(),
        "owner_authorization_channel": "synthetic_canary",
        "payload": {"synthetic_canary": True, "execution_mode": "SYNTHETIC_CANARY"},
        "claim_token": "tok_canary",
        "lease_until": "2020-01-01T00:00:00+00:00",
        "do_not_auto_dispatch": False,
    }
    task.update(over)
    return task


def test_owner_ide_task_is_never_fenced() -> None:
    task = {
        "task_id": "ops_444b08483101",
        "status": "in_progress",
        "assignee": "cursor",
        "do_not_auto_dispatch": True,
        "revision": 9000,
        "payload": {},
    }
    assert should_fence_synthetic_canary(task) == (False, "")


def test_fresh_synthetic_canary_is_not_fenced() -> None:
    task = _canary(
        revision=2,
        created_at=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    )
    assert should_fence_synthetic_canary(task)[0] is False


def test_revision_budget_fences_orphan_canary() -> None:
    ok, reason = should_fence_synthetic_canary(_canary(revision=80))
    assert ok is True
    assert reason == "synthetic_canary_revision_budget"


def test_age_budget_fences_orphan_canary() -> None:
    ok, reason = should_fence_synthetic_canary(_canary(revision=3))
    assert ok is True
    assert reason == "synthetic_canary_age_budget"


def test_claim_admission_denies_over_budget_canary() -> None:
    task = _canary(status="awaiting_cursor_claim", claim_token="", owner_authorized_at="2026-12-25T18:36:46Z")
    out = claim_admission(task, provider="cursor", ready=True)
    assert out["eligible"] is False
    assert "budget" in out["reason"]


def test_external_repair_skips_over_budget_canary() -> None:
    ok, reason = external_repair_may_auto_claim(_canary())
    assert ok is False
    assert "budget" in reason


def test_expired_lease_recovery_supersedes_over_budget_canary() -> None:
    col = MagicMock()
    col.find.return_value.sort.return_value.limit.return_value = [_canary()]
    db = MagicMock()
    db.__getitem__.return_value = col
    with (
        patch("raphiia_openai.mongo_store.get_db", return_value=db),
        patch("inneros_core_runtime.self_heal_metrics.record_self_heal_incident"),
    ):
        out = recover_expired_lease_interactive_ops_tasks()
    assert out["ok"] is True
    assert out["recovered"][0]["status"] == "superseded"
    assert out["recovered"][0]["fenced"] is True
    set_doc = col.update_one.call_args.args[1]["$set"]
    assert set_doc["status"] == "superseded"
    assert set_doc["execution_stop"] is True


def test_fence_write_is_noop_when_not_synthetic() -> None:
    col = MagicMock()
    db = MagicMock()
    db.__getitem__.return_value = col
    out = fence_synthetic_canary(
        {"task_id": "ops_fe9c467ba30f", "do_not_auto_dispatch": True, "status": "in_progress"},
        db=db,
    )
    assert out["fenced"] is False
    col.update_one.assert_not_called()
