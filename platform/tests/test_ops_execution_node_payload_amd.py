"""target_execution_node en payload debe mandar a AMD, no default Intel."""

from __future__ import annotations

from inneros_core_runtime import ops_execution_node_routing as oenr


def test_create_honors_payload_target_execution_node_amd() -> None:
    doc = {
        "assignee": "antigravity",
        "preferred_provider": "antigravity",
        "title": "[Competencia/Externo/ANTIGRAVITY]",
        "payload": {"target_execution_node": "amd", "repo_optional": True},
    }
    oenr.apply_execution_node_at_create(doc)
    assert doc["target_execution_node"] == "amd"
    assert doc["payload"]["owner_execution_node"] == "amd"


def test_resolve_prefers_payload_target_execution_node() -> None:
    task = {
        "assignee": "antigravity",
        "payload": {
            "target_execution_node": "amd",
            "owner_execution_node": "intel",
        },
    }
    node, _src = oenr.resolve_target_node(task, "antigravity")
    assert node == "amd"