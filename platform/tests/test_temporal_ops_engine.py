"""Comprehensive Unit Tests for Temporal Ops Engine with Docker Sandbox and LangGraph."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from inneros_core_runtime.docker_sandbox_executor import DockerSandboxExecutor
from inneros_core_runtime.temporal_activities import (
    AgentState,
    ProtocolMutationGuard,
    TaskEnvelopeV1,
    _build_langgraph_agent,
)


class TestDockerSandboxExecutor(unittest.TestCase):
    def test_sandbox_initialization(self):
        sandbox = DockerSandboxExecutor()
        self.assertEqual(sandbox.image, "inneros-sandbox:latest")
        self.assertEqual(sandbox.memory_limit, "2g")
        self.assertEqual(sandbox.cpus_limit, "1.5")
        self.assertEqual(sandbox.network, "none")

    def test_sandbox_run_command_nonexistent_worktree(self):
        sandbox = DockerSandboxExecutor()
        res = sandbox.run_command(cmd=["echo", "test"], worktree_path="/path/that/does/not/exist")
        self.assertFalse(res["ok"])
        self.assertIn("does not exist", res["stderr"])

    def test_sandbox_fallback_execution(self):
        sandbox = DockerSandboxExecutor()
        with TemporaryDirectory() as tmpdir:
            res = sandbox._run_fallback(
                cmd=["python3", "-c", "print('hello_sandbox')"],
                worktree=Path(tmpdir),
                env_vars={"FOO": "BAR"},
                timeout=10,
            )
            self.assertTrue(res["ok"])
            self.assertIn("hello_sandbox", res["stdout"])


class TestProtocolMutationGuard(unittest.TestCase):
    def test_terminal_immutability(self):
        envelope = TaskEnvelopeV1(task_id="ops_test_1", title="Test", status="completed", assignee="antigravity")
        res = ProtocolMutationGuard.validate_mutation(
            envelope=envelope,
            caller_agent="antigravity",
            acknowledged_revision=1,
        )
        self.assertFalse(res["allowed"])
        self.assertEqual(res["reason"], "TASK_TERMINAL")

    def test_pending_human_review_immutability(self):
        envelope = TaskEnvelopeV1(task_id="ops_test_2", title="Test", status="pending_human_review", assignee="antigravity")
        res = ProtocolMutationGuard.validate_mutation(
            envelope=envelope,
            caller_agent="antigravity",
            acknowledged_revision=1,
        )
        self.assertFalse(res["allowed"])
        self.assertEqual(res["reason"], "TASK_TERMINAL")

    def test_ownership_enforcement(self):
        envelope = TaskEnvelopeV1(task_id="ops_test_3", title="Test", status="in_progress", assignee="antigravity")
        res = ProtocolMutationGuard.validate_mutation(
            envelope=envelope,
            caller_agent="codex",
            acknowledged_revision=1,
        )
        self.assertFalse(res["allowed"])
        self.assertEqual(res["reason"], "TASK_NOT_ASSIGNED")

    def test_revision_stale_detection(self):
        envelope = TaskEnvelopeV1(task_id="ops_test_4", title="Test", status="in_progress", assignee="antigravity", revision=5)
        res = ProtocolMutationGuard.validate_mutation(
            envelope=envelope,
            caller_agent="antigravity",
            acknowledged_revision=4,
        )
        self.assertFalse(res["allowed"])
        self.assertEqual(res["reason"], "STALE_TASK_REVISION")

    def test_valid_mutation_allowed(self):
        envelope = TaskEnvelopeV1(task_id="ops_test_5", title="Test", status="in_progress", assignee="antigravity", revision=2)
        res = ProtocolMutationGuard.validate_mutation(
            envelope=envelope,
            caller_agent="antigravity",
            acknowledged_revision=2,
        )
        self.assertTrue(res["allowed"])
        self.assertEqual(res["reason"], "ALLOWED")


class TestLangGraphSupervisorReasoning(unittest.TestCase):
    def test_supervisor_graph_optional_compile(self):
        graph = _build_langgraph_agent()
        if graph is None:
            self.skipTest("langgraph not installed")
        initial_state: AgentState = {
            "task_id": "ops_test_pass",
            "task_class": "coding",
            "evidence": {
                "commit_sha": "a" * 40,
                "objective_files_count": 1,
                "files_count": 1,
                "test_results": {"ok": True, "exit_code": 0},
            },
            "phase": "init",
            "reasons": [],
            "trajectory_ok": True,
        }
        res = graph.invoke(initial_state)
        self.assertIn(res.get("verdict"), {"PASS", "CHANGES_REQUIRED"})
        self.assertEqual(res.get("phase"), "done")


if __name__ == "__main__":
    unittest.main()
