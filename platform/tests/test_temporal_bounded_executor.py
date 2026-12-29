"""Offline tests for Temporal → bounded executor bridge."""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from inneros_core_runtime import temporal_bounded_executor as tbe


class TemporalBoundedExecutorTests(unittest.TestCase):
    def test_repo_platform_dir_standalone_msp_repo(self) -> None:
        with TemporaryDirectory() as tmp:
            wt = Path(tmp)
            (wt / "tests").mkdir()
            (wt / "tests" / "test_msp.py").write_text("def test_x(): pass\n", encoding="utf-8")
            self.assertEqual(tbe._repo_platform_dir(wt), wt)

    def test_foreign_repo_verifies_its_own_suite(self) -> None:
        command = tbe._default_verify_command({
            "repo": "Rafa-Innerchispa/inneros-autonomous-msp",
            "task_class": "coding",
        })
        self.assertEqual(command, ["python3", "-m", "pytest", "-q"])
        self.assertNotIn("platform/tests/test_temporal_bounded_executor.py", command)

    def test_foreign_repo_never_syncs_platform_bridge_by_default(self) -> None:
        envelope = {
            "task_id": "ops_foreign_repo_verification",
            "repo": "Rafa-Innerchispa/inneros-autonomous-msp",
            "task_class": "verification",
            "assignee": "qwen_coding",
        }
        with TemporaryDirectory() as tmp:
            with (
                patch.object(tbe, "_ensure_repo_worktree", return_value=Path(tmp)),
                patch.object(tbe, "sync_bridge_artifacts") as sync_bridge,
                patch.object(tbe, "objective_change_count", return_value=(0, [], [])),
                patch.object(tbe, "_git_diff_summary", return_value=(0, "")),
                patch(
                    "inneros_core_runtime.local_execution_plane.run_command_allowlisted",
                    return_value={
                        "ok": True,
                        "command_result": {"ok": True, "returncode": 0, "stdout": "tests passed"},
                    },
                ) as run_cmd,
            ):
                result = tbe.run_bounded_executor(envelope, tmp, {})
            self.assertTrue(result["ok"])
            self.assertEqual(result["bridge_artifact_paths"], [])
            sync_bridge.assert_not_called()
            command = run_cmd.call_args.kwargs["command"]
            self.assertEqual(command, ["python3", "-m", "pytest", "-q"])

    def test_foreign_repo_generated_tests_omit_platform_bridge_suite(self) -> None:
        envelope = {
            "task_id": "ops_foreign_repo_generated_tests",
            "repo": "Rafa-Innerchispa/inneros-autonomous-msp",
            "task_class": "coding",
            "assignee": "qwen_coding",
        }
        with TemporaryDirectory() as tmp:
            worktree = Path(tmp)
            test_file = worktree / "tests" / "test_consumer_role.py"
            test_file.parent.mkdir(parents=True)
            test_file.write_text("def test_valid(): assert True", encoding="utf-8")
            with (
                patch.object(tbe, "_ensure_repo_worktree", return_value=worktree),
                patch.object(tbe, "objective_change_count", return_value=(1, ["tests/test_consumer_role.py"], [])),
                patch.object(tbe, "_git_diff_summary", return_value=(1, "+ tests/test_consumer_role.py")),
                patch(
                    "inneros_core_runtime.governed_model_writes.apply_candidate_response",
                    return_value={"ok": True, "files_touched": ["tests/test_consumer_role.py"]},
                ),
                patch(
                    "inneros_core_runtime.local_execution_plane.run_command_allowlisted",
                    return_value={
                        "ok": True,
                        "command_result": {"ok": True, "returncode": 0, "stdout": "1 passed"},
                    },
                ) as runner,
            ):
                result = tbe.run_bounded_executor(
                    envelope, tmp, {"ok": True, "response": '{"files":[]}'}
                )
            self.assertTrue(result["ok"], result)
            command = runner.call_args.kwargs["command"]
            self.assertIn("tests/test_consumer_role.py", command)
            self.assertNotIn("platform/tests/test_temporal_bounded_executor.py", command)

    def test_default_work_branch_is_generated(self) -> None:
        branch = tbe.default_work_branch({"task_id": "ops_187da9289132"})
        self.assertTrue(branch.startswith("local-agent/temporal-"))

    def test_sync_bridge_artifacts_copies_known_files(self) -> None:
        with TemporaryDirectory() as tmp:
            wt = Path(tmp)
            with patch.object(tbe, "CANONICAL_PLATFORM_ROOT", Path(__file__).resolve().parents[1]):
                touched = tbe.sync_bridge_artifacts(wt)
            self.assertTrue(any("temporal_bounded_executor.py" in path for path in touched))

    def test_run_bounded_executor_uses_allowlisted_command(self) -> None:
        envelope = {
            "task_id": "ops_bridge_canary",
            "correlation_id": "corr-bridge",
            "repo": "Rafa-Innerchispa/innerops-agentic-platform",
            "task_class": "verification",
            "assignee": "dev_swarm",
            "base_ref": "main",
        }
        fake_wt = "/tmp/fake-worktree"
        with (
            patch.object(tbe, "_ensure_repo_worktree", return_value=Path(fake_wt)),
            patch.object(tbe, "sync_bridge_artifacts", return_value=["platform/inneros_core_runtime/temporal_activities.py"]),
            patch.object(tbe, "_git_diff_summary", return_value=(1, "+ platform/inneros_core_runtime/temporal_activities.py")),
            patch(
                "inneros_core_runtime.local_execution_plane.run_command_allowlisted",
                return_value={
                    "ok": True,
                    "command_result": {"ok": True, "returncode": 0, "stdout": "1 passed"},
                },
            ) as run_cmd,
        ):
            result = tbe.run_bounded_executor(envelope, fake_wt, {"response": "plan"})
        self.assertFalse(result.get("candidate_only"))
        self.assertFalse(result.get("requires_bounded_executor"))
        self.assertTrue(result.get("ok"))
        self.assertEqual(result["test_results"]["exit_code"], 0)
        run_cmd.assert_called_once()

    def test_generated_test_is_actually_run_by_bounded_executor(self) -> None:
        envelope = {
            "task_id": "ops_real_code_canary",
            "correlation_id": "corr-generated",
            "repo": "Rafa-Innerchispa/innerops-agentic-platform",
            "task_class": "coding",
            "assignee": "dev_swarm",
            "base_ref": "main",
            "objective": "Add a meaningful Python regression test",
        }
        with TemporaryDirectory() as tmp:
            wt = Path(tmp)
            rel = "platform/tests/test_generated_retry.py"
            generated = wt / rel
            generated.parent.mkdir(parents=True)
            generated.write_text("def test_true(): assert True\n", encoding="utf-8")
            with (
                patch.object(tbe, "_ensure_repo_worktree", return_value=wt),
                patch.object(tbe, "objective_change_count", return_value=(1, [rel], [])),
                patch.object(tbe, "_git_diff_summary", return_value=(1, "+ " + rel)),
                patch(
                    "inneros_core_runtime.governed_model_writes.apply_candidate_response",
                    return_value={"ok": True, "files_touched": [rel], "writes": []},
                ),
                patch(
                    "inneros_core_runtime.local_execution_plane.run_command_allowlisted",
                    return_value={
                        "ok": True,
                        "command_result": {"ok": True, "returncode": 0, "stdout": "5 passed"},
                    },
                ) as runner,
            ):
                result = tbe.run_bounded_executor(
                    envelope, str(wt), {"ok": True, "response": '{"files":[]}'},
                )
            self.assertTrue(result["ok"], result)
            verified = runner.call_args.kwargs["command"]
            self.assertIn(rel, verified)
            # Objective tests skip the Temporal bridge self-test pin.
            self.assertNotIn(
                "platform/tests/test_temporal_bounded_executor.py",
                verified,
            )

    def test_run_bounded_executor_materializes_model_json_before_verify(self) -> None:
        envelope = {
            "task_id": "ops_materialize_canary",
            "correlation_id": "corr-mat",
            "repo": "Rafa-Innerchispa/innerops-agentic-platform",
            "task_class": "coding",
            "assignee": "dev_swarm",
            "base_ref": "main",
            "objective": "Add platform/tests/test_p0_materialized.py",
        }
        fake_wt = Path("/tmp/fake-worktree-mat")
        candidate = {
            "ok": True,
            "response": '{"summary":"ok","files":[{"path":"platform/tests/test_p0_materialized.py","content":"def test_x():\\n    assert True\\n"}]}',
        }
        with (
            patch.object(tbe, "_ensure_repo_worktree", return_value=fake_wt),
            patch.object(tbe, "sync_bridge_artifacts", return_value=[]),
            patch.object(tbe, "_git_diff_summary", return_value=(1, "+ platform/tests/test_p0_materialized.py")),
            patch.object(tbe, "objective_change_count", return_value=(1, ["platform/tests/test_p0_materialized.py"], [])),
            patch(
                "inneros_core_runtime.governed_model_writes.apply_candidate_response",
                return_value={"ok": True, "files_touched": ["platform/tests/test_p0_materialized.py"], "writes": []},
            ) as apply_writes,
            patch(
                "inneros_core_runtime.local_execution_plane.run_command_allowlisted",
                return_value={"ok": True, "command_result": {"ok": True, "returncode": 0}},
            ),
        ):
            result = tbe.run_bounded_executor(envelope, str(fake_wt), candidate)
        apply_writes.assert_called_once()
        self.assertTrue(result.get("ok"))
        self.assertIn("model_materialization", result)

    def test_pytest_execution_does_not_shadow_stdlib_platform(self) -> None:
        """Regression test for AttributeError: module 'platform' has no attribute 'system'."""
        from inneros_core_runtime import local_execution_plane as lep

        with TemporaryDirectory() as tmp:
            wt = Path(tmp)
            (wt / "platform" / "inneros_core_runtime").mkdir(parents=True)
            (wt / "platform" / "tests").mkdir(parents=True)
            (wt / "platform" / "tests" / "test_stdlib_platform.py").write_text(
                "import platform\n\ndef test_stdlib_system():\n    assert bool(platform.system())\n",
                encoding="utf-8",
            )
            cmd = tbe._default_verify_command(
                {
                    "repo": "Rafa-Innerchispa/innerops-agentic-platform",
                    "verify_tests": ["platform/tests/test_stdlib_platform.py"],
                }
            )
            self.assertIn("--import-mode=importlib", cmd)
            res = lep._run(cmd, wt, timeout_seconds=30)
            self.assertTrue(res["ok"], f"pytest failed: {res.get('stderr')} {res.get('stdout')}")

    def test_read_only_coding_task_makes_no_writes_and_passes_gate(self) -> None:
        """Regression test for task_class=coding + payload.read_only=True incompatibility."""
        import asyncio
        from inneros_core_runtime.temporal_activities import activity_validate_completion_gate

        envelope = {
            "task_id": "ops_1ecfd620b613",
            "correlation_id": "REVENUE-ENGINE-FUNNEL-20261202",
            "repo": "Rafa-Innerchispa/innerops-agentic-platform",
            "task_class": "coding",
            "execution_lane": "internal",
            "assignee": "ralfia",
            "base_ref": "main",
            "payload": {"read_only": True, "target_execution_node": "amd"},
        }
        candidate = {
            "ok": True,
            "response": '{"summary":"CommerceOps read-only audit complete","audit_findings":["ok"]}',
            "worker_host": "ralphi-ia-ver-10",
            "inference_host": "ralfiia-amd",
            "model": "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
            "provider": "local-amd-5",
            "inference_evidence": {"worker_host": "ralphi-ia-ver-10", "inference_host": "ralfiia-amd"},
        }
        with TemporaryDirectory() as tmp:
            wt = Path(tmp)
            with (
                patch.object(tbe, "_ensure_repo_worktree", return_value=wt),
                patch.object(tbe, "sync_bridge_artifacts") as sync_mock,
                patch.object(tbe, "objective_change_count", return_value=(0, [], [])),
                patch.object(tbe, "_git_diff_summary", return_value=(0, "")),
                patch("inneros_core_runtime.governed_model_writes.apply_candidate_response") as apply_mock,
                patch(
                    "inneros_core_runtime.local_execution_plane.run_command_allowlisted",
                    return_value={"ok": True, "command_result": {"ok": True, "returncode": 0, "stdout": "1 passed"}},
                ),
            ):
                result = tbe.run_bounded_executor(envelope, str(wt), candidate)
            sync_mock.assert_not_called()
            apply_mock.assert_not_called()
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["read_only"])
            self.assertEqual(result["files_count"], 0)
            self.assertEqual(result["worker_host"], "ralphi-ia-ver-10")
            self.assertEqual(result["inference_host"], "ralfiia-amd")

            with patch(
                "inneros_core_runtime.ops_global_completion_gate.shared_pre_temporal_denials",
                return_value=[],
            ):
                gate = asyncio.run(activity_validate_completion_gate(envelope, result))
            self.assertTrue(gate["passed"], gate)
            self.assertEqual(gate["mode"], "read_only_local_audit")

    def test_coding_task_does_not_sync_bridge_artifacts_by_default(self) -> None:
        envelope = {
            "task_id": "ops_no_bridge_pollute",
            "correlation_id": "corr-nobridge",
            "repo": "Rafa-Innerchispa/innerops-agentic-platform",
            "task_class": "coding",
            "assignee": "dev_swarm",
            "base_ref": "main",
        }
        with TemporaryDirectory() as tmp:
            wt = Path(tmp)
            with (
                patch.object(tbe, "_ensure_repo_worktree", return_value=wt),
                patch.object(tbe, "sync_bridge_artifacts") as sync_mock,
                patch.object(tbe, "objective_change_count", return_value=(0, [], [])),
                patch.object(tbe, "_git_diff_summary", return_value=(0, "")),
                patch(
                    "inneros_core_runtime.local_execution_plane.run_command_allowlisted",
                    return_value={"ok": True, "command_result": {"ok": True, "returncode": 0}},
                ),
            ):
                tbe.run_bounded_executor(envelope, str(wt), {"ok": False, "response": ""})
            sync_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()

def test_guard_local_inference_admits_worker_starting_status(monkeypatch):
    from inneros_core_runtime import execution_resource_guard as erg

    captured = {}

    class _FakeCol:
        def find_one(self, *a, **kw):
            return {}
        def update_one(self, *a, **kw):
            return None
        def find_one_and_update(self, query, update, **kw):
            if "task_id" in query:
                captured["query"] = query
                return {"task_id": query["task_id"], "status": "worker_starting"}
            return {"_id": "slot0"}

    class _FakeDB:
        def __getitem__(self, name):
            return _FakeCol()

    monkeypatch.setattr(erg.mongo_store, "get_db", lambda: _FakeDB())
    tok = erg._context.set({"task_id": "ops_test_ws", "token": "tok123"})
    try:
        @erg.guard_local_inference
        def _dummy():
            return {"ok": True, "model": "qwen"}

        res = _dummy()
    finally:
        erg._context.reset(tok)

    assert res["ok"] is True
    assert "worker_starting" in captured["query"]["status"]["$in"]
    assert "dispatched" in captured["query"]["status"]["$in"]
