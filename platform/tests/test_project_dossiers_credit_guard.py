"""Project dossiers and credit guard."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from inneros_core_runtime import ops_credit_guard as ocg
from inneros_core_runtime import ops_dispatch_policy as odp
from inneros_core_runtime import project_dossiers as pdoss


class ProjectDossiersTests(unittest.TestCase):
    @patch("inneros_core_runtime.project_dossiers.mongo_store.get_db")
    def test_handoff_includes_topology(self, mock_db: MagicMock) -> None:
        dossier_col = MagicMock()
        ops_col = MagicMock()
        db = MagicMock()

        def _col(name: str) -> MagicMock:
            if name == pdoss.COL:
                return dossier_col
            if name == pdoss.OPS_COL:
                return ops_col
            return MagicMock()

        db.__getitem__.side_effect = _col
        mock_db.return_value = db
        dossier_col.find_one.return_value = {
            "project_id": "secure-commerce",
            "display_name": "Secure Commerce",
            "summary": "Checkout Stripe",
            "rolling_context": "",
            "active_blockers": [],
            "repos": ["Rafa-Innerchispa/foo"],
            "coordination_topology": pdoss._coordination_topology(),
        }
        ops_col.find.return_value.sort.return_value.limit.return_value = []
        out = pdoss.get_project_handoff("secure-commerce")
        self.assertTrue(out.get("ok"))
        self.assertIn("owner_vault", out.get("handoff_markdown") or "")
        self.assertEqual(out.get("project_id"), "secure-commerce")


class CreditGuardTests(unittest.TestCase):
    def test_no_external_spend_forbids_cloud(self) -> None:
        task = {"payload": {"no_external_spend": True}, "assignee": "antigravity"}
        self.assertTrue(odp.task_forbids_paid_cloud(task))

    def test_local_first_blocks_antigravity_headless(self) -> None:
        task = {"payload": {"no_external_spend": True}, "task_class": "coding"}
        blocked = ocg.antigravity_headless_allowed(task, innocuous_canary=False)
        self.assertFalse(blocked.get("allowed"))
        self.assertEqual(blocked.get("error"), "local_first_no_headless_antigravity")

    def test_pause_after_failure_sets_dispatch_block(self) -> None:
        task = {"payload": {"no_external_spend": True}}
        patch = ocg.pause_patch_after_failure(task, error_code="bounded_failed")
        self.assertTrue(patch.get("do_not_auto_dispatch"))
        self.assertIn("credit_pause_until", patch.get("payload") or {})


if __name__ == "__main__":
    unittest.main()