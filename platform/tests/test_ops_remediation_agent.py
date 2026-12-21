"""Tests for AG-57 ops remediation classification (no Mongo required)."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from inneros_core_runtime import ops_remediation_agent as ora


class OpsRemediationAgentTests(unittest.TestCase):
    def test_classify_gate_replay_when_mismatch_and_work_present(self) -> None:
        task = {
            "task_id": "ops_test_gate",
            "status": "failed",
            "remediation_attempts": 0,
            "claim_token": "tok",
            "candidate_evidence": {"commit_sha": "a" * 40, "test_results": {"ok": True, "exit_code": 0}},
            "candidate_agent_result": {"execution_node_mismatch": True},
            "payload": {"target_node": "intel"},
        }
        self.assertEqual(ora.classify_remediation(task), "gate_replay")

    def test_classify_skips_protected_canary(self) -> None:
        with patch("inneros_core_runtime.ops_lifecycle.is_protected_live_canary", return_value=True):
            self.assertIsNone(ora.classify_remediation({"task_id": "ops_e23af9238701", "status": "failed"}))

    def test_classify_replay_temporal_when_pending(self) -> None:
        task = {
            "task_id": "ops_pending",
            "status": "verification",
            "remediation_attempts": 0,
            "pending_temporal_completion": {"signal": "cursor_execution_complete", "payload": {}},
        }
        self.assertEqual(ora.classify_remediation(task), "replay_temporal")

    def test_gate_replay_dry_run(self) -> None:
        task = {
            "task_id": "ops_dry",
            "status": "failed",
            "claim_token": "abc",
            "payload": {"target_node": "intel", "fail_closed_on_node_mismatch": True},
            "candidate_evidence": {"commit_sha": "b" * 40},
            "candidate_agent_result": {
                "observed_execution_role": "intel",
                "execution_host": "ralphi-ia-ver-10",
                "test_results": {"exit_code": 0, "ok": True},
            },
        }
        out = ora._gate_replay(task, dry_run=True)
        self.assertTrue(out.get("ok"))
        self.assertTrue(out.get("dry_run"))


if __name__ == "__main__":
    unittest.main()