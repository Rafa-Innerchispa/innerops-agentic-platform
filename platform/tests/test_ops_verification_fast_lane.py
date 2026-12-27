"""Regression: verification fast lane must not bypass completion gate or owner criteria."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from inneros_core_runtime import ops_independent_reviewer as oir
from inneros_core_runtime import ops_task_review_cycle as otrc
from inneros_core_runtime import ops_verification_fast_lane as ovfl


class OpsVerificationFastLaneTests(unittest.TestCase):
    def test_cluster_ids_requires_env_not_hardcoded(self) -> None:
        with patch.dict("os.environ", {}, clear=False):
            import os

            os.environ.pop("INNEROS_VERIFICATION_FAST_LANE_TASKS", None)
            self.assertEqual(ovfl._cluster_ids(), [])

    def test_run_pytest_requires_objective_paths_not_p0_fallback(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as wt:
            task = {
                "task_id": "ops_x",
                "worktree": wt,
                "headless_evidence_receipt": {"commit_sha": "a" * 40},
            }
            with patch.object(ovfl, "subprocess") as sp:
                out = ovfl.run_pytest_for_task(task)
            self.assertFalse(out["ok"])
            self.assertEqual(out.get("error"), "no_objective_test_paths")
            sp.run.assert_not_called()

    def test_objective_test_targets_from_receipt(self) -> None:
        task = {
            "headless_evidence_receipt": {
                "objective_paths": [
                    "platform/tests/test_ops_intel_supervisor.py",
                    "platform/inneros_core_runtime/foo.py",
                ]
            }
        }
        targets = ovfl._objective_test_targets(task)
        self.assertEqual(targets, ["tests/test_ops_intel_supervisor.py"])

    @patch.object(ovfl, "_ack_supervisor_memory", return_value={"ok": True, "memory_revision": 3})
    def test_enrich_preserves_payload_evidence_required(self, _ack: MagicMock) -> None:
        stores: dict[str, dict] = {}
        payload_before = {
            "evidence_required": ["commit_sha", "pytest objective", "owner sign-off"],
            "review_checklist_pending": ["dot_delivery"],
            "review_cycle_active": True,
        }
        doc = {
            "task_id": "ops_fl",
            "revision": 4,
            "status": "changes_required",
            "payload": dict(payload_before),
            "candidate_evidence": {},
            "headless_evidence_receipt": {
                "commit_sha": "b" * 40,
                "objective_paths": ["platform/tests/test_ops_verification_fast_lane.py"],
            },
            "worktree": "/wt",
        }
        stores["ops_fl"] = dict(doc)

        class _Col:
            def find_one(self, filt, *args, **kwargs):
                if filt.get("task_id") == "ops_fl":
                    return dict(stores["ops_fl"])
                return None

            def update_one(self, filt, upd):
                res = MagicMock(modified_count=0)
                if filt.get("task_id") != "ops_fl" or filt.get("revision") != doc["revision"]:
                    return res
                stores["ops_fl"].update(upd.get("$set", {}))
                stores["ops_fl"]["revision"] = doc["revision"] + 1
                res.modified_count = 1
                return res

        db = MagicMock()
        db.__getitem__ = lambda self, name: _Col()
        with patch.object(ovfl, "run_pytest_for_task", return_value={"ok": True, "exit_code": 0, "targets": ["t"]}):
            with patch.object(ovfl, "_notify_phase"):
                with patch.object(ovfl.mongo_store, "get_db", return_value=db):
                    out = ovfl.enrich_task_evidence("ops_fl")
        self.assertTrue(out["ok"])
        saved = stores["ops_fl"]
        self.assertEqual(saved["payload"]["evidence_required"], payload_before["evidence_required"])
        self.assertEqual(saved["payload"]["review_checklist_pending"], payload_before["review_checklist_pending"])
        self.assertTrue(saved["payload"]["review_cycle_active"])
        built = saved["candidate_evidence"]
        self.assertNotIn("approval", str(built.get("review", "")))
        self.assertNotIn("human_review", built)

    def test_try_finalize_does_not_force_pass_against_assessment(self) -> None:
        assessment = oir.ReviewAssessment(
            task_id="ops_y",
            confidence=0.99,
            recommended_verdict=otrc.VERDICT_CHANGES_REQUIRED,
            findings="gate criteria pending",
        )
        task = {"task_id": "ops_y", "status": "verification"}
        with patch.object(ovfl.mongo_store, "get_db") as gdb:
            col = MagicMock()
            col.find_one.return_value = task
            gdb.return_value.__getitem__.return_value = col
            with patch.object(ovfl, "clear_stale_headless", return_value=False):
                with patch.object(ovfl, "enrich_task_evidence", return_value={"ok": True}):
                    with patch.object(oir, "assess_task", return_value=assessment):
                        with patch.object(oir, "review_ops_task", return_value={"ok": True, "verdict": "CHANGES_REQUIRED"}) as rev:
                            with patch.object(otrc, "submit_review_verdict") as submit:
                                out = ovfl.try_finalize_task("ops_y")
        self.assertFalse(out["ok"])
        self.assertEqual(out.get("verdict"), otrc.VERDICT_CHANGES_REQUIRED)
        rev.assert_called_once()
        submit.assert_not_called()


if __name__ == "__main__":
    unittest.main()