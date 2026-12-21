"""capability_runtime operational probes stay fail-closed on business blockers."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from inneros_core_runtime.ops_capability_runtime_executor import run_capability_runtime


class CapabilityRuntimeExecutorTests(unittest.TestCase):
    def test_quote_dry_run_stays_blocked_without_client(self) -> None:
        out = run_capability_runtime({"title": "[m100x2] Quote dry_run #1", "objective": "quote dry_run"})
        self.assertFalse(out["ok"])
        self.assertTrue(out["blocked"])
        self.assertEqual(out["reason"], "client_not_found")
        self.assertEqual(out["test_results"]["exit_code"], 2)

    def test_runtime_health_uses_mongo_ping(self) -> None:
        with patch("raphiia_openai.mongo_store.get_db") as get_db:
            get_db.return_value.command.return_value = {"ok": 1}
            with patch(
                "inneros_core_runtime.ops_capability_runtime_executor._http_json",
                return_value={"ok": True},
            ):
                out = run_capability_runtime({"title": "Coordination plane", "objective": "coordination"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["test_results"]["exit_code"], 0)


if __name__ == "__main__":
    unittest.main()
