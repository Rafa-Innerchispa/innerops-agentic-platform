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
        db = MagicMock()
        col = MagicMock()
        db.__getitem__.return_value = col
        mock_db.return_value = db
        out = iaf.register_ide_work_session(agent_id="cursor", project_id="inneros", task_id="ops_x", node="intel")
        self.assertTrue(out.get("ok"))
        self.assertEqual(out["session"]["agent_id"], "cursor")
        col.update_one.assert_called_once()

    @patch("inneros_core_runtime.ide_agent_fabric.log_project_activity")
    @patch("inneros_core_runtime.ide_agent_fabric.mongo_store.get_db")
    def test_register_kiro_session_without_ops(self, mock_db: MagicMock, mock_log: MagicMock) -> None:
        db = MagicMock()
        col = MagicMock()
        db.__getitem__.return_value = col
        mock_db.return_value = db
        out = iaf.register_ide_work_session(
            agent_id="kiro",
            node="intel",
            ide_surface="cli",
            branch="main",
            objective="direct IDE, no ops",
            credits_status="promo_window",
        )
        self.assertTrue(out.get("ok"))
        sess = out["session"]
        self.assertEqual(sess["agent_id"], "kiro")
        self.assertIsNone(sess["task_id"])
        self.assertFalse(sess["ops_required"])
        self.assertEqual(sess["branch"], "main")
        self.assertIn("heartbeat_at", sess)
        mock_log.assert_not_called()

    def test_register_strips_secretish_objective(self) -> None:
        self.assertEqual(iaf._safe_text("api_key=sk-live-not-this", 100), "")
        self.assertEqual(iaf._safe_text("arreglar Muse CLI", 100), "arreglar Muse CLI")

    @patch("inneros_core_runtime.ide_agent_fabric.log_project_activity")
    @patch("inneros_core_runtime.ide_agent_fabric.register_ide_work_session")
    @patch("inneros_core_runtime.memory.agent_messages.ack_dispatch_messages_for_task")
    @patch("inneros_core_runtime.agent_context_bootstrap.bootstrap")
    @patch("inneros_core_runtime.ide_agent_fabric.mongo_store.get_db")
    def test_resume_acks_inbox_for_same_ops(
        self,
        mock_db: MagicMock,
        mock_boot: MagicMock,
        mock_ack: MagicMock,
        mock_sess: MagicMock,
        _mock_log: MagicMock,
    ) -> None:
        col = MagicMock()
        col.find_one.return_value = {
            "task_id": "ops_78d6a80fca99",
            "repo": "Rafa-Innerchispa/innerops-agentic-platform",
            "status": "verification",
            "payload": {},
        }
        mock_db.return_value = {iaf.OPS_COL: col}
        mock_boot.return_value = {"package_digest": "abc", "ok": True}
        mock_ack.return_value = {"ok": True, "acked": ["msg_06f63f03dceaf5b6"]}
        mock_sess.return_value = {"ok": True, "session": {"session_id": "sess_test"}}
        with patch("inneros_core_runtime.execution_binding.resolve_execution_binding", return_value={"ok": True}):
            with patch("inneros_core_runtime.execution_binding.owner_execution_summary", return_value={}):
                with patch("inneros_core_runtime.ops_dispatch_policy.apply_dispatch_policy", side_effect=lambda t: t):
                    with patch("inneros_core_runtime.ops_dispatch_policy.task_forbids_paid_cloud", return_value=False):
                        out = iaf.resume_ops_task(task_id="ops_78d6a80fca99", agent_id="cursor")
        self.assertTrue(out.get("ok"))
        mock_ack.assert_called_once_with("ops_78d6a80fca99", "cursor")
        self.assertEqual(out["inbox_ack"]["acked"], ["msg_06f63f03dceaf5b6"])
        self.assertEqual(out["inbox_ack"]["session_id"], "sess_test")


if __name__ == "__main__":
    unittest.main()