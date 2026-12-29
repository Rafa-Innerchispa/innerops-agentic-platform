from __future__ import annotations

from inneros_core_runtime.universal_memory import _ops_projection, build_live_summary


def test_ops_projection_three_truths() -> None:
    row = {
        "task_id": "ops_test123",
        "status": "claimed",
        "assignee": "cursor",
        "payload": {"execution_lane": "A", "tenant_id": "tenant_demo"},
        "claim_token": "abc",
        "lease_until": "2099-01-01T00:00:00+00:00",
        "completion_certification": {"status": "pending"},
        "workflow_id": "ops_task:ops_test123",
    }
    proj = _ops_projection(row)
    assert proj["lane"] == "A"
    assert proj["tenant_id"] == "tenant_demo"
    assert proj["execution_truth"]["workflow_id"] == "ops_task:ops_test123"
    assert proj["certification_truth"]["completion_certification"] == "pending"


def test_live_summary_not_certified_by_default() -> None:
    summary = build_live_summary(projections={"active_tasks": [{}]}, cluster_degradation={}, revision=1)
    assert summary["certified"] is False
    assert summary["truth_model"]["canonical_unit"] == "ops_*"