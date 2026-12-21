from __future__ import annotations

from unittest.mock import MagicMock, patch

from inneros_core_runtime import ops_task_retry as otr


def test_digest_not_found() -> None:
    with patch("inneros_core_runtime.ops_task_retry.mongo_store.get_db") as gdb:
        col = MagicMock()
        gdb.return_value.__getitem__.return_value = col
        col.find_one.return_value = None
        out = otr.ops_task_failure_digest("ops_missing")
    assert out["ok"] is False


def test_retry_creates_superseding_task() -> None:
    prior = {
        "task_id": "ops_old",
        "status": "failed",
        "title": "T",
        "objective": "Do work",
        "assignee": "cursor",
        "preferred_provider": "cursor",
        "correlation_id": "CORR",
        "task_class": "coding",
        "execution_lane": "cursor_interactive",
        "payload": {"bounded_verify_policy": "skip_generic_pytest"},
    }
    db = MagicMock()
    col = MagicMock()
    db.__getitem__.return_value = col
    col.find_one.side_effect = [dict(prior), dict(prior)]

    with (
        patch("inneros_core_runtime.ops_task_retry.mongo_store.get_db", return_value=db),
        patch(
            "inneros_core_runtime.ops_task_retry.create_ops_task",
            return_value={"ok": True, "task_id": "ops_new", "task": {"created_at": "now"}},
        ) as create,
    ):
        out = otr.retry_ops_task("ops_old", reason="test")
    assert out["ok"] is True
    assert out["task_id"] == "ops_new"
    kwargs = create.call_args.kwargs
    assert kwargs["supersedes_task_id"] == "ops_old"
    assert kwargs["payload"]["admission_profile_override"] == "coding"
    col.update_one.assert_called_once()