"""Durable review loop: CAS, dedup, authorization, contradiction reconcile."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from inneros_core_runtime import ops_durable_review_loop as odrl
from inneros_core_runtime import ops_task_evals as ote


class TestOpsTaskEvals(unittest.TestCase):
    def test_files_count_mismatch_detected(self):
        ev = {
            "objective_files_count": 7,
            "files_count": 0,
            "test_results": {"ok": True, "exit_code": 0},
            "commit_sha": "d9f47fd" + "0" * 32,
        }
        scored = ote.score_evidence_against_rubric(
            task_id="ops_bdac6c9876f4",
            task_class="coding",
            evidence=ev,
            rubric=ote.rubric_for_task_class("coding"),
        )
        self.assertIn("files_count_mismatch_receipt_vs_objective", scored["reasons"])

    def test_fault_injection_catalog(self):
        case = ote.fault_injection_case("false_pass")
        self.assertEqual(case["verdict"], "PASS")


class TestDurableReviewLoop(unittest.TestCase):
    def _mock_db(self, task: dict):
        db = MagicMock()
        tasks_col = MagicMock()
        review_col = MagicMock()
        review_col.find_one.return_value = None

        def col(name):
            if name == "ralfia_ops_tasks":
                return tasks_col
            if name == odrl.REVIEW_COL:
                return review_col
            return MagicMock()

        db.__getitem__.side_effect = col
        tasks_col.find_one.return_value = task
        tasks_col.update_one.return_value = MagicMock(modified_count=1)
        review_col.insert_one.return_value = None
        return db, tasks_col

    @patch("inneros_core_runtime.durable_coordination_spine.publish_event")
    @patch("inneros_core_runtime.ops_durable_review_loop.mongo_store")
    def test_record_review_changes_required(self, mock_mongo, mock_publish):
        mock_publish.return_value = {"ok": True}
        task = {
            "task_id": "ops_401ee72cac99",
            "status": "verification",
            "revision": 17,
            "task_class": "coding",
            "candidate_evidence": {"objective_files_count": 0, "files_count": 0},
        }
        db, _ = self._mock_db(task)
        mock_mongo.get_db.return_value = db
        out = odrl.record_supervisor_review(
            "ops_401ee72cac99",
            evidence={"objective_files_count": 0, "files_count": 0, "test_results": {"ok": False, "exit_code": 1}},
            idempotency_key="review-1",
            use_langgraph=False,
        )
        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("status"), "changes_required")

    def test_reconcile_contradiction_dry_run(self):
        task = {
            "task_id": "ops_bdac6c9876f4",
            "status": "completed",
            "revision": 17,
            "review_last_verdict": "CHANGES_REQUIRED",
            "verified_receipt": {"files_count": 0},
            "objective_files_count": 7,
            "candidate_evidence": {"commit_sha": "d9f47fd" + "0" * 32, "objective_files_count": 7},
        }
        db, tasks_col = self._mock_db(task)
        with patch("inneros_core_runtime.ops_durable_review_loop.mongo_store") as mock_mongo:
            mock_mongo.get_db.return_value = db
            out = odrl.reconcile_completed_vs_review_required(
                "ops_bdac6c9876f4",
                preserve_commit_sha="d9f47fd" + "0" * 32,
                dry_run=True,
            )
        self.assertTrue(out["proposal"]["contradiction"])
        self.assertEqual(out["proposal"]["target_patch"]["status"], "changes_required")


class TestOwnerResumeSameTask(unittest.TestCase):
    @patch("inneros_core_runtime.ops_durable_review_loop.authorize_review_retry")
    @patch("inneros_core_runtime.ops_durable_review_loop.mongo_store")
    def test_owner_routes_changes_required_to_retry(self, mock_mongo, mock_auth):
        mock_auth.return_value = {"ok": True, "task_id": "ops_x", "status": "in_progress"}
        db = MagicMock()
        db.__getitem__.return_value.find_one.return_value = {
            "task_id": "ops_x",
            "status": "changes_required",
            "review_recoverable": True,
        }
        mock_mongo.get_db.return_value = db
        out = odrl.owner_approve_resume_same_task(
            "ops_x", owner_actor="RAFAEL", nonce="n1", channel="telegram",
        )
        self.assertTrue(out.get("ok"))
        mock_auth.assert_called_once()

    @patch("inneros_core_runtime.ops_durable_review_loop.mongo_store")
    def test_owner_skips_when_not_changes_required(self, mock_mongo):
        db = MagicMock()
        db.__getitem__.return_value.find_one.return_value = {"task_id": "ops_x", "status": "queued"}
        mock_mongo.get_db.return_value = db
        out = odrl.owner_approve_resume_same_task("ops_x", owner_actor="RAFAEL", nonce="n1", channel="push")
        self.assertFalse(out.get("ok"))
        self.assertFalse(out.get("routed", True))


class TestLangGraphSupervisor(unittest.TestCase):
    def test_deterministic_supervisor_without_langgraph(self):
        from inneros_core_runtime.langgraph_supervisor_reasoning import run_semantic_supervisor_review

        ev = {
            "commit_sha": "a" * 40,
            "objective_files_count": 1,
            "files_count": 1,
            "test_results": {"ok": True, "exit_code": 0},
        }
        out = run_semantic_supervisor_review(task_id="ops_t", task_class="coding", evidence=ev)
        self.assertIn(out.get("verdict"), {"PASS", "CHANGES_REQUIRED"})
        self.assertIn(out.get("backend"), {"deterministic_rubric", "langgraph_supervisor"})


if __name__ == "__main__":
    unittest.main()