from __future__ import annotations

from unittest.mock import patch

from inneros_core_runtime.capability_gateway import capability_describe, capability_invoke, capability_search


def test_coordination_ops_create_task_capability_registered():
    described = capability_describe("coordination.ops.create_task.v1")
    assert described["ok"] is True
    assert described["capability"]["capability_id"] == "coordination.ops.create_task.v1"


def test_capability_search_finds_create_ops():
    found = capability_search("create_ops_task Dot ops order", max_results=12)
    ids = [c["capability_id"] for c in found.get("capabilities", [])]
    assert "coordination.ops.create_task.v1" in ids


def test_invoke_requires_idempotency_key():
    out = capability_invoke(
        "coordination.ops.create_task.v1",
        {"assignee": "antigravity", "title": "test"},
        idempotency_key="test-idem-1",
    )
    assert out.get("error") == "idempotency_key_required" or "idempotency" in str(out).lower()


@patch("inneros_core_runtime.coordination_live.create_ops_task", return_value={"ok": True, "task_id": "ops_test12345678"})
def test_invoke_delegates_to_create_ops_task(mock_create):
    out = capability_invoke(
        "coordination.ops.create_task.v1",
        {
            "assignee": "antigravity",
            "title": "Dot callable test",
            "objective": "smoke",
            "execution_node": "amd",
            "idempotency_key": "dot-cap-smoke-001",
            "from_agent": "chatgpt",
        },
        idempotency_key="exec-dot-cap-smoke-001",
        context={"caller": "dot"},
    )
    assert out.get("ok") is True
    assert out.get("task_id") == "ops_test12345678"
    mock_create.assert_called_once()
    kwargs = mock_create.call_args.kwargs
    assert kwargs["execution_node"] == "amd"
    assert kwargs["idempotency_key"] == "dot-cap-smoke-001"