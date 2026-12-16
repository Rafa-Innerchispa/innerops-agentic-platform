"""Tests for phased OPS delivery and partial terminal resolution."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from inneros_core_runtime import ops_phased_delivery as opd
from inneros_core_runtime import execution_receipts as receipts


class TestOpsPhasedDelivery(unittest.TestCase):
    def test_infer_phases_from_objective(self) -> None:
        task = {
            "title": "Implement fix and render studio video for Devpost",
            "task_class": "coding",
        }
        phases = opd.infer_delivery_phases(task)
        self.assertIn(opd.PHASE_CODE, phases)
        self.assertIn(opd.PHASE_VERIFY, phases)
        self.assertIn(opd.PHASE_MEDIA, phases)

    def test_recommend_partial_when_verify_passes_but_no_commit(self) -> None:
        task = {"title": "coding task", "task_class": "coding"}
        evidence = {
            "receipt_error": "no_new_commit_for_task",
            "test_results": {"exit_code": 0, "ok": True},
        }
        report = opd.evaluate_delivery_phases(task, evidence)
        self.assertEqual(report["recommended_terminal"], "partial")

    def test_negated_media_keyword_does_not_infer_media_phase(self) -> None:
        task = {
            "title": "Verificar cola OPS con canario Antigravity (sin video)",
            "objective": "Ejecutar test real de la cola; no render, sin media.",
            "task_class": "verification",
        }
        phases = opd.infer_delivery_phases(task)
        self.assertNotIn(opd.PHASE_MEDIA, phases)
        self.assertNotIn(opd.PHASE_CODE, phases)

    def test_media_substring_inside_word_does_not_infer_media_phase(self) -> None:
        task = {
            "title": "Verificar cola OPS",
            "objective": "Esperar autorización mediante ntfy / InnerOS Push y cerrar con evidencia.",
            "task_class": "verification",
        }
        phases = opd.infer_delivery_phases(task)
        self.assertNotIn(opd.PHASE_MEDIA, phases)

    def test_verification_canary_passing_tests_completes_without_commit(self) -> None:
        task = {
            "title": "Verificar cola OPS con canario Antigravity (sin video)",
            "task_class": "verification",
            "payload": {"repo_optional": True, "worktree_required": False},
        }
        evidence = {
            "receipt_error": "git_baseline_or_head_missing",
            "test_results": {"exit_code": 0, "ok": True},
        }
        report = opd.evaluate_delivery_phases(task, evidence)
        self.assertEqual(report["recommended_terminal"], "completed")

    def test_recommend_failed_when_nothing_passes(self) -> None:
        task = {"title": "coding", "task_class": "coding"}
        evidence = {"receipt_error": "no_new_commit_for_task"}
        report = opd.evaluate_delivery_phases(task, evidence)
        self.assertEqual(report["recommended_terminal"], "failed")

    def test_binding_block_stays_blocked(self) -> None:
        task = {"title": "coding", "task_class": "coding"}
        evidence = {
            "blocked_reason": "command_not_allowlisted",
            "test_results": {"exit_code": 0, "ok": True},
        }
        status, _ = opd.resolve_terminal_on_executor_failure(
            task, evidence, requested_status="blocked"
        )
        self.assertEqual(status, "blocked")

    def test_uncommitted_snapshot_finds_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "t@example.com"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "t"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            (root / "hello.txt").write_text("hi", encoding="utf-8")
            subprocess.run(["git", "add", "hello.txt"], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "base"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            base = receipts.git_head(root)
            (root / "obj.py").write_text("x = 1\n", encoding="utf-8")
            snap = receipts.worktree_uncommitted_objective_snapshot(root, base)
            self.assertTrue(snap.get("ok"), snap)
            self.assertIn("obj.py", snap.get("objective_paths") or [])

    def test_partial_resolution_with_uncommitted_code(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "t@example.com"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "t"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            (root / "README").write_text("base", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "base"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            base = receipts.git_head(root)
            (root / "feat.py").write_text("pass\n", encoding="utf-8")
            task = {"title": "implement feat", "task_class": "coding"}
            evidence = {"receipt_error": "no_new_commit_for_task"}
            status, ev = opd.resolve_terminal_on_executor_failure(
                task,
                evidence,
                requested_status="blocked",
                worktree=root,
                before_sha=base,
            )
            self.assertEqual(status, "partial")
            self.assertTrue(ev.get("phased_delivery", {}).get("salvageable"))


if __name__ == "__main__":
    unittest.main()