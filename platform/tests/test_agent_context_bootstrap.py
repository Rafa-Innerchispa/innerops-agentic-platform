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


if __name__ == "__main__":
    unittest.main()