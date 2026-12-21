"""Capability executions must be recoverable after in-process store is cleared."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from inneros_core_runtime import capability_gateway as cg


def test_capability_execution_loads_from_mongo_when_not_in_memory() -> None:
    exec_id = "exec_test123456"
    stored = {
        "ok": True,
        "execution_id": exec_id,
        "capability_id": "studio.status.v1",
        "status": "COMPLETED",
        "result": {"ok": True},
    }
    cg._EXECUTIONS_STORE.clear()
    mock_col = MagicMock()
    mock_col.find_one.return_value = dict(stored)
    mock_db = MagicMock()
    mock_db.__getitem__.return_value = mock_col

    with patch("raphiia_openai.mongo_store.get_db", return_value=mock_db):
        out = cg.capability_execution(exec_id, action="status")

    assert out.get("ok") is True
    assert (out.get("execution") or {}).get("execution_id") == exec_id
    mock_col.find_one.assert_called_once()