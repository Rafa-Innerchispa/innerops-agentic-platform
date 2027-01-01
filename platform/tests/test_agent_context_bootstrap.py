"""agent.context.bootstrap.v1"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from inneros_core_runtime import agent_context_bootstrap as acb


class AgentContextBootstrapTests(unittest.TestCase):
    @patch("inneros_core_runtime.agent_context_bootstrap.mongo_store.get_db")
    @patch("raphiia_openai.coordination_live.get_coordination_live")
    def test_bootstrap_capability_shape(self, mock_live: MagicMock, mock_db: MagicMock) -> None:
        mock_live.return_value = {"revision": 42, "open_ops_count": 3, "mandatory_reads": ["HUB/ESTADO_VIVO.md"]}
        mock_db.return_value.find_one.return_value = None
        out = acb.bootstrap(agent_id="cursor", project_id="inneros-agentic-platform", context_budget_chars=8000)
        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("capability"), acb.CAPABILITY_ID)
        self.assertIn("package_markdown", out)
        self.assertIn("estimated_context_tokens", (out.get("package_structured") or {}).get("metrics", {}))
        sources = (out.get("package_structured") or {}).get("sources") or []
        self.assertTrue(any(s.get("ref") == "get_coordination_live" for s in sources))

    def test_global_instructions_no_vault_secrets(self) -> None:
        self.assertNotIn("api_key", acb.GLOBAL_AGENT_BOOTSTRAP_INSTRUCTIONS.lower())

    @patch("inneros_core_runtime.ide_agent_fabric.register_ide_work_session")
    @patch("inneros_core_runtime.agent_context_bootstrap.mongo_store.get_db")
    @patch("inneros_core_runtime.agent_context_bootstrap.bootstrap")
    def test_update_session_context_persists_ops(
        self,
        mock_boot: MagicMock,
        mock_db: MagicMock,
        mock_reg: MagicMock,
    ) -> None:
        mock_boot.return_value = {
            "ok": True,
            "package_markdown": "# base",
            "package_structured": {"metrics": {}},
            "package_digest": "old",
        }
        db = MagicMock()
        col = MagicMock()
        col.find_one.return_value = {
            "task_id": "ops_ctx1",
            "status": "changes_required",
            "review_verdict": "CHANGES_REQUIRED",
            "review_findings": "añadir tests",
            "payload": {"review_cycle_active": True},
            "assignee": "cursor",
        }
        db.__getitem__.return_value = col
        mock_db.return_value = db
        mock_reg.return_value = {"ok": True, "session": {"session_id": "s1"}}

        out = acb.update_session_context(agent_id="cursor", task_id="ops_ctx1", reason="test")
        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("capability"), acb.UPDATE_CAPABILITY_ID)
        self.assertTrue(out.get("ops_persisted"))
        self.assertIn("Ciclo de revisión", out.get("package_markdown") or "")
        col.update_one.assert_called_once()

    def test_admission_repair_skipped_for_dev_swarm(self) -> None:
        from inneros_core_runtime import ops_remediation_agent as ora

        task = {"assignee": "dev_swarm", "payload": {}}
        self.assertTrue(ora._admission_repair_skipped(task))


if __name__ == "__main__":
    unittest.main()