"""A task must survive a Temporal outage instead of vanishing.

create_ops_task used to return temporal_task_admission_failed and write nothing,
so an owner order that arrived while the spine was down disappeared: no task in
the queue, no error trail in Mongo, nothing to retry. The order was simply lost.
"""
from __future__ import annotations

from unittest import mock

from inneros_core_runtime import coordination_live


def _mock_db():
    tasks = mock.MagicMock()
    tasks.find_one.return_value = None
    state = mock.MagicMock()
    state.find_one.return_value = {"revision": 1}
    return tasks, {
        "ralfia_ops_tasks": tasks,
        "ralfia_coordination_state": state,
        "ralfia_agent_messages": mock.MagicMock(),
        "ralfia_coordination_log": mock.MagicMock(),
    }


def test_task_is_persisted_when_temporal_refuses_admission() -> None:
    tasks, db = _mock_db()
    with mock.patch("raphiia_openai.mongo_store.get_db", return_value=db):
        with mock.patch("inneros_core_runtime.coordination_live._publish_task_event"):
            with mock.patch("raphiia_openai.memory.agent_messages.create_agent_message"):
                with mock.patch(
                    "inneros_core_runtime.durable_coordination_spine.start_task_workflow",
                    return_value={"ok": False, "error": "temporal_unavailable"},
                ):
                    res = coordination_live.create_ops_task(
                        assignee="antigravity",
                        title="Work that must not be lost",
                        checklist=["Do it"],
                        project_id="inneros",
                    )

    assert res["ok"] is False
    assert res["error"] == "temporal_task_admission_failed"
    # The order is not silently dropped: it is recorded and retryable.
    assert res.get("persisted") is True
    assert res.get("retryable") is True

    written = {}
    for call in tasks.update_one.call_args_list:
        update = call[0][1].get("$set") if len(call[0]) > 1 else None
        if isinstance(update, dict) and update.get("status") == "pending_temporal_admission":
            written = update
            break
    assert written, "no pending_temporal_admission record was written"
    assert written["admission_error"] == "temporal_task_admission_failed"
    assert written["do_not_auto_dispatch"] is True, (
        "an unadmitted task must not be auto-dispatched before it has a workflow"
    )
    assert written["admission_details"] == {"ok": False, "error": "temporal_unavailable"}
