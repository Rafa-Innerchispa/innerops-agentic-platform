from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from inneros_core_runtime import ide_agent_fabric as iaf


class IdeAgentFabricTests(unittest.TestCase):
    def test_infer_node_amd(self) -> None:
        self.assertEqual(iaf.infer_execution_node(node="amd"), "amd")
        self.assertEqual(iaf.infer_execution_node(host="ralphi-lenovo-windows"), "windows")

    @patch("inneros_core_runtime.ide_agent_fabric.log_project_activity")
    @patch("inneros_core_runtime.ide_agent_fabric.mongo_store.get_db")
    def test_register_session(self, mock_db: MagicMock, _mock_log: MagicMock) -> None:
        col = MagicMock()
        mock_db.return_value = col
        out = iaf.register_ide_work_session(agent_id="cursor", project_id="inneros", task_id="ops_x", node="intel")
        self.assertTrue(out.get("ok"))
        self.assertEqual(out["session"]["agent_id"], "cursor")
        col.update_one.assert_called_once()


if __name__ == "__main__":
    unittest.main()