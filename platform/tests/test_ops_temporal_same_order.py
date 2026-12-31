from inneros_core_runtime import ops_temporal_same_order as oso


def test_verification_is_not_zombie_retry():
    task = {
        "task_id": "ops_63bb",
        "status": "verification",
        "correlation_id": "same-order",
        "assignee": "cursor",
    }
    out = oso.reconcile_same_order(task, dry_run=True)
    assert out["ok"] is True
    assert out["action"] == "would_replay_or_wait_review"
    assert "zombie" not in str(out.get("action"))


def test_same_order_keys():
    keys = oso.same_order_keys({"correlation_id": "c1", "source_message_id": "msg_1", "idempotency_key": "c1"})
    assert keys == ["c1", "msg_1"]
