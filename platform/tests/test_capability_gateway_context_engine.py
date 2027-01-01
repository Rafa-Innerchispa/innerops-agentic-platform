"""Context engine capabilities replace expediente MCP tools removed from chatgpt_compact."""

from __future__ import annotations

import sys
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import capability_gateway as cg
from inneros_core_runtime import mcp_profiles as mp


def test_context_engine_capabilities_registered():
    expected = (
        "project.handoff.get.v1",
        "project.dossier.upsert.v1",
        "coordination.topology.get.v1",
        "agent.context.bootstrap.v1",
        "agent.context.update.v1",
        "agent.context.checkpoint.v1",
        "inneros.resume_ops_task.v1",
        "ide.work_session.register.v1",
    )
    for cap_id in expected:
        describe = cg.capability_describe(cap_id)
        assert describe["ok"] is True, cap_id
        assert describe["capability"]["capability_id"] == cap_id

    search = cg.capability_search("get_project_handoff", max_results=10)
    assert search["ok"] is True
    ids = {row["capability_id"] for row in search["capabilities"]}
    assert "project.handoff.get.v1" in ids


def test_chatgpt_compact_is_exactly_25_tools():
    compact = mp.get_profile("chatgpt_compact")
    assert compact["ok"] is True
    tools = compact["tools"]
    assert len(tools) == 25
    assert compact["max_tools"] == 25
    removed = {
        "get_project_handoff",
        "upsert_project_dossier",
        "get_coordination_topology",
        "agent_context_bootstrap",
        "agent_context_update",
        "agent_context_checkpoint",
        "inneros_resume_ops_task",
        "register_ide_work_session",
    }
    assert not removed.intersection(tools)
    assert "capability_invoke" in tools
    assert "dev_swarm_scope_status" in tools