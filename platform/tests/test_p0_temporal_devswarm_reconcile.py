"""P0 Temporal / Dev Swarm control-plane reconcile regressions (offline)."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from inneros_core_runtime import local_model_router as lmr
from inneros_core_runtime import ops_model_pin as omp
from inneros_core_runtime import ops_headless_zombie_reconciler as ohz
from inneros_core_runtime import ops_temporal_executor_reconcile as oter
from inneros_core_runtime import temporal_activities as ta
from inneros_core_runtime import temporal_bounded_executor as tbe


class P0TemporalDevSwarmReconcileTests(unittest.TestCase):
    def test_local_handoff_label_passes_cursor_pin_check(self) -> None:
        task = {
            "preferred_model": "local-first-handoff",
            "effective_model": "local-first-handoff",
        }
        self.assertIsNone(
            omp.validate_pinned_model_fields(expected="composer-2.5-fast", task=task)
        )

    def test_zombie_reconciler_skips_verification_tasks(self) -> None:
        task = {"task_id": "ops_v", "status": "verification", "assignee": "cursor"}
        self.assertEqual(ohz._is_zombie(task), (False, ""))

    def test_zombie_does_not_promote_on_resource_guard_success_only(self) -> None:
        task = {
            "task_id": "ops_guard_only",
            "status": "in_progress",
            "assignee": "cursor",
            "headless_execution_finished_at": "2026-01-01T00:00:00+00:00",
            "resource_guard": {"last_outcome": "success"},
            "headless_last_result": {"completion_submitted": False},
        }
        is_z, reason = ohz._is_zombie(task)
        self.assertTrue(is_z)
        self.assertEqual(reason, "headless_finished_status_stuck")

    def test_skip_default_bridge_verify_for_control_plane_scope(self) -> None:
        env = {
            "repo": "Rafa-Innerchispa/innerops-agentic-platform",
            "payload": {"scope": "control_plane_temporal_dev_swarm_worktree_only"},
        }
        cmd = tbe._default_verify_command(env)
        self.assertNotIn("test_temporal_bounded_executor.py", " ".join(cmd))

    def test_fail_closed_blocks_amd_to_intel_capacity_redirect(self) -> None:
        bare = lmr.run_local_model.__wrapped__
        with patch.object(
            lmr, "classify_task_runtime",
            return_value={
                "task_type": "coding",
                "recommended_provider": "local-amd-5",
                "recommended_backend": "vllm",
                "recommended_model": "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
                "reason": "test",
                "capacity": {},
            },
        ), patch.object(
            lmr, "gpu_capacity_state", return_value={"preferred_node": "intel", "intel_relief_available": True}
        ):
            out = bare(
                task_type="coding",
                prompt="ping",
                preferred_node="amd",
                fail_closed_node_routing=True,
            )
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("error"), "execution_node_mismatch_fail_closed")

    def test_temporal_activity_blocks_node_mismatch_before_bounded_executor(self) -> None:
        envelope = {
            "task_id": "ops_amd",
            "task_class": "coding",
            "repo": "Rafa-Innerchispa/innerops-agentic-platform",
            "payload": {
                "target_execution_node": "amd",
                "fail_closed_on_node_mismatch": True,
                "required_claim_execution_role": "amd",
            },
        }
        worktree_info = {"worktree": "/tmp/wt"}

        reserve = {"ok": True, "task_id": "ops_amd", "token": "unit"}

        async def _run() -> dict:
            with patch("inneros_core_runtime.execution_resource_guard.reserve", return_value=reserve), patch(
                "inneros_core_runtime.execution_resource_guard.finish"
            ), patch.object(
                ta.local_model_router,
                "run_local_model",
                return_value={"ok": True, "response": "{}", "selected_model": "qwen", "selected_node": "intel"},
            ), patch("inneros_core_runtime.cursor_headless_lanes.node_role", return_value="intel"), patch(
                "inneros_core_runtime.cursor_headless_lanes.hostname", return_value="ralphi-ia-ver-10"
            ), patch.object(tbe, "run_bounded_executor") as bounded:
                out = await ta._execute_budgeted_internal_graph(envelope, worktree_info)
            bounded.assert_not_called()
            return out

        out = asyncio.run(_run())
        self.assertFalse(out.get("ok"))
        self.assertTrue(out.get("execution_node_mismatch"))

    def test_temporal_executor_reconcile_replays_pending(self) -> None:
        task = {
            "task_id": "ops_pending",
            "status": "in_progress",
            "revision": 3,
            "pending_temporal_completion": {"signal": "cursor_execution_complete", "payload": {}},
        }
        coll = MagicMock()
        coll.find.return_value.sort.return_value.limit.return_value = [task]
        db = {oter.OPS_TASKS_COL: coll}
        with patch.object(oter.mongo_store, "get_db", return_value=db), patch.object(
            oter.ol, "replay_pending_temporal_completion", return_value={"ok": True, "replayed": True}
        ) as replay, patch.object(oter.ol, "is_protected_live_canary", return_value=False):
            out = oter.reconcile_temporal_executor_projection(limit=5, dry_run=False)
        replay.assert_called_once()
        self.assertTrue(out["actions"][0].get("replayed"))


if __name__ == "__main__":
    unittest.main()