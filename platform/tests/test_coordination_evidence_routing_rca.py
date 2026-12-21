"""RCA ops_cfb24d754b78: evidence routing, MCP contracts, node steering (fail-closed)."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from inneros_core_runtime import ops_coordination_evidence_routing as ocer
from inneros_core_runtime import temporal_activities as ta


class CoordinationEvidenceRoutingRcaTests(unittest.TestCase):
    def test_mcp_create_ops_task_strips_null_string_fields(self) -> None:
        raw = {
            "ok": True,
            "task_id": "ops_cfb24d754b78",
            "source_message_id": None,
            "error": None,
            "owner_reference_line": "line",
        }
        out = ocer.normalize_create_ops_task_tool_result(raw)
        self.assertNotIn("error", out)
        self.assertNotIn("source_message_id", out)
        self.assertEqual(out["task_id"], "ops_cfb24d754b78")

    def test_lift_runner_test_results_from_bounded_executor(self) -> None:
        envelope = {"task_id": "ops_cfb24d754b78", "assignee": "cursor"}
        agent = {
            "commit_sha": "a" * 40,
            "test_results": {},
            "bounded_executor": {"test_results": {"exit_code": 0, "ok": True, "suite": ["x.py"]}},
        }
        merged = ocer.normalize_agent_result_for_gate(envelope, agent)
        self.assertEqual(merged["test_results"]["exit_code"], 0)
        self.assertTrue(merged["test_results"]["ok"])

    def test_empty_test_results_still_fails_gate_when_exit_code_required(self) -> None:
        envelope = {
            "task_class": "coding",
            "evidence_required": ["commit_sha", "test_results.exit_code"],
            "execution_lane": "cursor_headless",
        }
        agent = {
            "commit_sha": "b" * 40,
            "notes": "6 pruebas OK narrativas",
            "test_results": {},
        }
        gate = asyncio.run(ta.activity_validate_completion_gate(envelope, agent))
        self.assertFalse(gate["passed"])
        self.assertIn("required evidence missing", (gate.get("error") or "").lower())

    def test_structured_tests_routed_before_gate_checks(self) -> None:
        envelope = {"task_id": "ops_routing", "assignee": "cursor"}
        agent = {
            "commit_sha": "c" * 40,
            "test_results": {},
            "bounded_executor": {"test_results": {"exit_code": 0, "ok": True}},
        }
        merged = ocer.normalize_agent_result_for_gate(envelope, agent)
        gate_env = {
            "task_class": "verification",
            "evidence_required": ["commit_sha", "test_results.exit_code"],
        }
        gate = asyncio.run(ta.activity_validate_completion_gate(gate_env, merged))
        self.assertTrue(gate.get("passed"), gate)

    def test_lift_worktree_evidence_json_when_runner_left_empty_dict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp) / "flashops" / "docs"
            docs.mkdir(parents=True)
            (docs / "ops_demo_evidence.json").write_text(
                json.dumps(
                    {
                        "commit_sha": "d" * 40,
                        "test_results": {"ok": True, "exit_code": 0, "tests_passed": 6},
                    }
                ),
                encoding="utf-8",
            )
            envelope = {"task_id": "ops_70adae449f72", "worktree": tmp, "assignee": "cursor"}
            agent = {"commit_sha": "d" * 40, "test_results": {}, "notes": "6 passed"}
            merged = ocer.normalize_agent_result_for_gate(envelope, agent)
            self.assertEqual(merged["test_results"]["exit_code"], 0)
            self.assertTrue(merged["test_results"]["ok"])

    def test_amd_gpu_node_mismatch_blocked_at_global_gate(self) -> None:
        task = {
            "task_id": "ops_cfb24d754b78",
            "objective": "local-first Qwen flashops on AMD",
            "preferred_model": "QuantTrio/Qwen3-Coder-30B",
            "payload": {
                "target_node": "amd",
                "fail_closed_on_node_mismatch": True,
                "required_claim_execution_role": "amd",
            },
        }
        evidence = {
            "execution_node_mismatch": True,
            "execution_node_mismatch_detail": "target=amd observed_role=intel",
            "commit_sha": "d" * 40,
            "test_results": {"exit_code": 0, "ok": True},
        }
        err = ocer.node_mismatch_blocks_completion(task, evidence)
        self.assertEqual(err, "execution_node_mismatch_amd_or_gpu_required")

    def test_node_mismatch_fail_closed_pre_temporal(self) -> None:
        from inneros_core_runtime import ops_global_completion_gate as ogcg

        task = {
            "task_id": "ops_steering",
            "payload": {"fail_closed_on_node_mismatch": True, "target_node": "amd"},
        }
        ev = {"execution_node_mismatch": True, "test_results": {"exit_code": 0, "ok": True}}
        reasons = ogcg.shared_pre_temporal_denials(task, ev)
        self.assertIn("execution_node_mismatch_fail_closed", reasons)

    def test_cursor_headless_stamps_effective_model_and_transport(self) -> None:
        envelope = {
            "preferred_model": "composer-2.5-fast",
            "provider_transport": "local_sdk",
            "assignee": "cursor",
            "payload": {"target_node": "amd"},
        }
        with patch("inneros_core_runtime.cursor_headless_lanes.node_role", return_value="intel"):
            with patch("inneros_core_runtime.cursor_headless_lanes.hostname", return_value="ralphi-ia-ver-10"):
                out = ocer.stamp_execution_plane(
                    envelope,
                    {"headless_primary": "local_sdk", "execution_host": "ralphi-ia-ver-10"},
                )
        self.assertEqual(out["effective_model"], "composer-2.5-fast")
        self.assertEqual(out["effective_transport"], "local_sdk")
        self.assertTrue(out.get("execution_node_mismatch"))

    def test_gate_worker_does_not_false_positive_node_mismatch(self) -> None:
        """Temporal gate may run on AMD while Intel already executed and stamped the receipt."""
        envelope = {
            "assignee": "cursor",
            "payload": {
                "target_node": "intel",
                "fail_closed_on_node_mismatch": True,
                "required_claim_execution_role": "intel",
            },
        }
        agent = {
            "commit_sha": "a" * 40,
            "observed_execution_role": "intel",
            "execution_host": "ralphi-ia-ver-10",
            "test_results": {"exit_code": 0, "ok": True},
        }
        with patch("inneros_core_runtime.cursor_headless_lanes.node_role", return_value="amd"):
            with patch("inneros_core_runtime.cursor_headless_lanes.hostname", return_value="ralfia-amd"):
                merged = ocer.normalize_agent_result_for_gate(envelope, agent)
        self.assertFalse(merged.get("execution_node_mismatch"), merged)
        err = ocer.node_mismatch_blocks_completion({**envelope, "task_id": "ops_gate_fp"}, merged)
        self.assertIsNone(err)

    def test_provider_negative_antigravity_text_only_still_fails(self) -> None:
        envelope = {"task_class": "coding", "evidence_required": ["test_results.exit_code"]}
        agent = {
            "headless_primary": "antigravity_gemini_api",
            "commit_sha": "e" * 40,
            "summary": "six tests passed in narrative",
            "test_results": {},
        }
        gate = asyncio.run(ta.activity_validate_completion_gate(envelope, agent))
        self.assertFalse(gate["passed"])

    def test_provider_positive_codex_runner_receipt(self) -> None:
        envelope = {"assignee": "codex", "task_id": "ops_codex"}
        agent = {"runner": {"test_results": {"exit_code": 0, "ok": True}}}
        merged = ocer.normalize_agent_result_for_gate(envelope, agent)
        self.assertEqual(merged["test_results"]["exit_code"], 0)

    def test_provider_dev_swarm_requires_explicit_ok(self) -> None:
        envelope = {
            "task_class": "coding",
            "execution_lane": "local_dev_swarm",
            "objective": "patch",
            "evidence_required": ["test_results.exit_code"],
        }
        agent = {
            "test_results": {"exit_code": 0},
            "commit_sha": "f" * 40,
            "objective_paths": ["x.py"],
            "objective_files_count": 1,
        }
        gate = asyncio.run(ta.activity_validate_completion_gate(envelope, agent))
        self.assertFalse(gate["passed"])


if __name__ == "__main__":
    unittest.main()
