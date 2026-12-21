from __future__ import annotations

from unittest.mock import MagicMock, patch

from inneros_core_runtime import ops_lifecycle as ol


def test_submit_matrix_probe_completion_claims_and_signals() -> None:
    task = {
        "task_id": "ops_matrix01",
        "status": "queued",
        "revision": 0,
        "payload": {"matrix_probe": True},
    }
    db = MagicMock()
    col = MagicMock()
    db.__getitem__.return_value = col
    col.find_one.side_effect = [
        dict(task),
        {**task, "claim_token": "abcd", "status": "in_progress", "revision": 1},
        {**task, "claim_token": "abcd", "status": "verification", "revision": 2},
    ]
    col.update_one.return_value = MagicMock(modified_count=1)

    with (
        patch("raphiia_openai.mongo_store.get_db", return_value=db),
        patch(
            "inneros_core_runtime.durable_coordination_spine.signal_task_workflow",
            return_value={"ok": True},
        ),
        patch("inneros_core_runtime.ops_lifecycle.emit_chatgpt_completion_handoff", return_value={"ok": True}),
        patch("secrets.token_hex", return_value="abcd1234abcd5678"),
    ):
        out = ol.submit_matrix_probe_completion(
            "ops_matrix01",
            evidence={"summary": "probe ok", "evidence_source": "matrix40_internal_probe"},
        )
    assert out.get("ok") is True
    assert col.update_one.called