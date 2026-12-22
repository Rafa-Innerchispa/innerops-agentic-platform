"""Temporal workflow exposes durable review retry signal (AC99 contract)."""

from __future__ import annotations

from inneros_core_runtime.temporal_workflows import OpsTaskWorkflow


def test_ops_task_workflow_has_review_retry_signal() -> None:
    assert hasattr(OpsTaskWorkflow, "review_retry_authorized")
    assert callable(getattr(OpsTaskWorkflow, "review_retry_authorized"))