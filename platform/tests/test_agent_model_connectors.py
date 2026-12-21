from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_core_runtime import local_model_router
from inneros_core_runtime import coordination_live


def test_antigravity_routes_to_gemini_37() -> None:
    """Antigravity agent must route to Gemini 3.7 with Google vendor."""
    route = local_model_router.route_agent_model("antigravity")
    assert route["ok"] is True
    assert route["agent"] == "antigravity"
    assert route["provider"] == "antigravity"
    assert route["model"] == "gemini-3.7"
    assert route["vendor"] == "google"
    assert route["is_external"] is True
    assert "gemini-3.7" in route["available_models"]


def test_codex_routes_to_gpt_56() -> None:
    """Codex agent must route to OpenAI GPT (gpt-5.6 / gpt-sol)."""
    route = local_model_router.route_agent_model("codex")
    assert route["ok"] is True
    assert route["agent"] == "codex"
    assert route["provider"] == "codex"
    assert route["model"] == "gpt-5.6"
    assert route["vendor"] == "openai"
    assert route["is_external"] is True
    assert "gpt-5.6" in route["available_models"]
    assert "gpt-sol" in route["available_models"]


def test_cursor_routes_to_composer_25() -> None:
    """Cursor agent must route to Composer 2.5."""
    route = local_model_router.route_agent_model("cursor")
    assert route["ok"] is True
    assert route["agent"] == "cursor"
    assert route["provider"] == "cursor"
    assert route["model"] == "composer-2.5"
    assert route["vendor"] == "cursor"
    assert route["is_external"] is True
    assert "composer-2.5" in route["available_models"]


def test_cursor_blocks_grok_and_auto_models() -> None:
    """Cursor policy strictly blocks Grok and Auto/Router models."""
    for bad_model in ["grok", "grok-2", "auto", "router", "grok-beta"]:
        res = local_model_router.validate_cursor_model(bad_model)
        assert res["ok"] is False
        assert "BLOCK_MODEL_POLICY" in res["error"]


def test_cursor_accepts_composer_25_fast() -> None:
    """Cursor policy accepts Composer 2.5 Fast."""
    res = local_model_router.validate_cursor_model("composer-2.5")
    assert res["ok"] is True
    assert res["pinned_variant"] == "composer-2.5-fast"


def test_model_policy_status_surface_returns_caps_and_allowlists() -> None:
    """Model policy status returns desired/allowed/denied models and credit safety caps."""
    status = local_model_router.get_model_policy_status()
    assert status["ok"] is True
    assert "providers" in status
    assert "credit_safety_caps" in status
    assert status["credit_safety_caps"]["codex"]["daily"] == 3
    assert status["credit_safety_caps"]["cursor"]["daily"] == 5
    assert status["credit_safety_caps"]["antigravity"]["daily"] == 50


def test_local_agent_routes_to_local_model() -> None:
    """RalfIA local agent must route to local Qwen coder model."""
    route = local_model_router.route_agent_model("ralfia")
    assert route["ok"] is True
    assert route["agent"] == "ralfia"
    assert route["provider"] == "local"
    assert "Qwen" in route["model"] or "qwen" in route["model"]
    assert route["vendor"] == "qwen"
    assert route["is_external"] is False


def test_dev_swarm_routes_to_local_qwen() -> None:
    """Dev Swarm lane must route to dedicated local Qwen coder."""
    route = local_model_router.route_agent_model("dev_swarm")
    assert route["ok"] is True
    assert route["agent"] == "dev_swarm"
    assert route["provider"] == "local"
    assert route["transport"] == "vllm"
    assert route["is_external"] is False


def test_unknown_agent_falls_back_to_local_model_safely() -> None:
    """Any unspecified agent safely falls back to local execution without external spend."""
    route = local_model_router.route_agent_model("custom_internal_agent")
    assert route["ok"] is True
    assert route["provider"] == "local"
    assert route["is_external"] is False


def _inserted_doc(coll, provider: str):
    """create_ops_task persists with update_one(upsert=True); pick the right doc."""
    for call in coll.update_one.call_args_list:
        update = call[0][1].get("$set") if len(call[0]) > 1 else None
        if isinstance(update, dict) and update.get("preferred_provider") == provider:
            return update
    for call in coll.insert_one.call_args_list:
        doc = call[0][0]
        if isinstance(doc, dict) and doc.get("preferred_provider") == provider:
            return doc
    raise AssertionError(f"create_ops_task persisted nothing for {provider}")


def test_create_ops_task_auto_pins_agent_model() -> None:
    """When a task is created for an assignee, its preferred_model and preferred_provider are auto-pinned.

    Temporal admission is refused under pytest on purpose, so this test stubs the
    spine. Without the stub the task is (correctly) stored as
    pending_temporal_admission and the pinning assertions never run.
    """
    with mock.patch("raphiia_openai.mongo_store.get_db") as mock_db_getter:
        mock_coll = mock.MagicMock()
        mock_coll.find_one.return_value = None
        mock_state = mock.MagicMock()
        mock_state.find_one.return_value = {"revision": 1}
        mock_msg = mock.MagicMock()
        mock_log = mock.MagicMock()
        mock_db = {
            "ralfia_ops_tasks": mock_coll,
            "ralfia_coordination_state": mock_state,
            "ralfia_agent_messages": mock_msg,
            "ralfia_coordination_log": mock_log,
        }
        mock_db_getter.return_value = mock_db

        with mock.patch("inneros_core_runtime.coordination_live._publish_task_event"):
            with mock.patch("raphiia_openai.memory.agent_messages.create_agent_message"):
                with mock.patch(
                    "inneros_core_runtime.durable_coordination_spine.start_task_workflow",
                    return_value={"ok": True, "backend": "temporal", "task_id": "t",
                                  "workflow_id": "ops_task:t", "run_id": "r"},
                ):
                    # 1. Antigravity task
                    res_ag = coordination_live.create_ops_task(
                        assignee="antigravity",
                        title="Antigravity autonomous repair",
                        checklist=["Check health"],
                        project_id="inneros",
                    )
                    assert res_ag["ok"] is True
                    doc_ag = _inserted_doc(mock_coll, "antigravity")
                    assert doc_ag["preferred_provider"] == "antigravity"
                    # Pinned at creation from interactive_ops_runner._DEFAULT_PINNED
                    # so the queue records the model the runner will actually use.
                    assert doc_ag["preferred_model"] == "gemini-3.8-flash-medium"

                    # 2. Codex task
                    res_codex = coordination_live.create_ops_task(
                        assignee="codex",
                        title="Codex backend refactor",
                        checklist=["Refactor endpoints"],
                        project_id="inneros",
                    )
                    assert res_codex["ok"] is True
                    doc_codex = _inserted_doc(mock_coll, "codex")
                    assert doc_codex["preferred_provider"] == "codex"
                    assert doc_codex["preferred_model"] == "gpt-5.6-terra"


def test_cursor_policy_does_not_deny_legitimate_models_by_substring() -> None:
    """Regression: "auto" inside "nexus-auto" denied a real provider.

    InnerOS kept assigning Composer because the policy could not accept the
    model the owner was actually using. Denial must be exact-name or a
    deliberate vendor prefix, never an accidental substring.
    """
    for good in ("nexus-auto", "nexus/auto", "composer-2.5", "claude-sonnet-4.5"):
        res = local_model_router.validate_cursor_model(good)
        assert res["ok"] is True, good


def test_cursor_policy_still_blocks_auto_router_and_grok() -> None:
    """Control: the original prohibition must survive the fix."""
    for bad in ("auto", "router", "grok", "grok-2", "grok-beta", "cursor-auto"):
        res = local_model_router.validate_cursor_model(bad)
        assert res["ok"] is False, bad
        assert "BLOCK_MODEL_POLICY" in res["error"]
