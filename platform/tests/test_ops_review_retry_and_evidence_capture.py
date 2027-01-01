"""Regression tests for ops_8349430c9372, ops_e358053a6459, and ops_0acba9c44dba fixes.

Covers:
1. AG-62 RETRY_AUTHORIZED clears stale resource_guard.last_outcome='success' when
   completion_submitted is False and retry timestamp is newer than finished_at,
   while still blocking normal duplicate runs and completed submissions.
2. cursor_ops_runner and ops_lifecycle refresh workflow_id to the reopened
   generation (:g1/:g2) returned by ensure_temporal_has_claim_token before
   sending cursor_execution_complete.
3. ops_coordination_evidence_routing discovers committed platform/tests/test_*.py
   targets automatically when payload.verify_test_path is unset, capturing real
   structured test_results.exit_code (never inventing pass).
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from inneros_core_runtime import execution_resource_guard as erg
from inneros_core_runtime import ops_coordination_evidence_routing as ocer
from inneros_core_runtime import ops_lifecycle as ol


def test_review_retry_clears_stale_resource_success_only_when_authorized() -> None:
    task_retry = {
        "task_id": "ops_8349430c9372",
        "review_verdict": "RETRY_AUTHORIZED",
        "review_retry_generation": 1,
        "review_retry_authorized_at": "2027-01-01T09:24:05+00:00",
        "remediation_scheduled_at": "2027-01-01T12:28:38+00:00",
        "payload": {"review_cycle_active": True},
        "headless_last_result": {"completion_submitted": False},
    }
    ledger = {"last_outcome": "success", "finished_at": "2027-01-01T09:24:14+00:00", "attempts": 1}
    assert erg._review_retry_clears_prior_success(task_retry, ledger) is True

    # If completion was actually submitted, stay fail-closed.
    submitted = {**task_retry, "headless_last_result": {"completion_submitted": True}}
    assert erg._review_retry_clears_prior_success(submitted, ledger) is False

    # Normal task without RETRY_AUTHORIZED stays fail-closed.
    normal = {"task_id": "ops_normal", "payload": {}}
    assert erg._review_retry_clears_prior_success(normal, ledger) is False

    # Retry timestamp older than finished_at stays fail-closed.
    stale_retry = {
        **task_retry,
        "remediation_scheduled_at": None,
        "review_retry_authorized_at": "2027-01-01T09:20:00+00:00",
    }
    assert erg._review_retry_clears_prior_success(stale_retry, ledger) is False

    # Exhausted review generations stay fail-closed.
    exhausted = {**task_retry, "review_retry_generation": erg.MAX_EXECUTIONS + 1}
    assert erg._review_retry_clears_prior_success(exhausted, ledger) is False


def test_ops_lifecycle_uses_reopened_workflow_generation_for_completion_signal() -> None:
    task_before = {
        "task_id": "ops_0acba9c44dba",
        "status": "in_progress",
        "claim_token": "tok_live",
        "workflow_id": "ops_task:ops_0acba9c44dba",
        "workflow_generation": 0,
        "revision": 10,
    }
    task_after_reopen = {
        **task_before,
        "workflow_id": "ops_task:ops_0acba9c44dba:g1",
        "workflow_generation": 1,
    }
    calls = {"n": 0}

    def fake_find_one(*_a, **_kw):
        calls["n"] += 1
        return task_before if calls["n"] == 1 else task_after_reopen

    col = MagicMock()
    col.find_one.side_effect = fake_find_one
    col.update_one.return_value = MagicMock(matched_count=1, modified_count=1)
    db = MagicMock()
    db.__getitem__.return_value = col

    captured_wf: list[str] = []

    def fake_signal(_task, _sig, _payload, *, workflow_id=""):
        captured_wf.append(workflow_id)
        return {"ok": True, "workflow_id": workflow_id}

    with (
        patch("inneros_core_runtime.ops_lifecycle.mongo_store.get_db", return_value=db),
        patch(
            "inneros_core_runtime.ops_temporal_authority.ensure_temporal_has_claim_token",
            return_value={"ok": True, "workflow_id": "ops_task:ops_0acba9c44dba:g1"},
        ),
        patch(
            "inneros_core_runtime.durable_coordination_spine.ensure_task_workflow_then_signal",
            side_effect=fake_signal,
        ),
    ):
        res = ol.submit_completion_with_temporal_fallback(
            "ops_0acba9c44dba",
            claim_token="tok_live",
            status="completed",
            evidence={"commit_sha": "a" * 40, "test_results": {"exit_code": 0, "ok": True}},
            agent_result={"ok": True},
            actor="antigravity",
            signal_name="cursor_execution_complete",
        )
    assert res.get("ok") is True
    assert captured_wf == ["ops_task:ops_0acba9c44dba:g1"]


def test_resolve_worktree_verify_command_discovers_committed_platform_tests(tmp_path: Path) -> None:
    tests_dir = tmp_path / "platform" / "tests"
    tests_dir.mkdir(parents=True)
    t1 = tests_dir / "test_agent_context_bootstrap.py"
    t2 = tests_dir / "test_capability_gateway_context_engine.py"
    t1.write_text("def test_ok(): assert True\n", encoding="utf-8")
    t2.write_text("def test_ok(): assert True\n", encoding="utf-8")

    task = {
        "task_id": "ops_8349430c9372",
        "title": "InnerOS Live Context Injection",
        "evidence_required": ["test_results estructurado con exit_code"],
        "payload": {},
    }
    cmd = ocer._resolve_worktree_verify_command(
        task,
        tmp_path,
        objective_paths=[
            "platform/inneros_core_runtime/agent_context_bootstrap.py",
            "platform/tests/test_agent_context_bootstrap.py",
            "platform/tests/test_capability_gateway_context_engine.py",
        ],
    )
    assert cmd is not None
    assert "-m" in cmd and "pytest" in cmd
    assert "tests/test_agent_context_bootstrap.py" in cmd
    assert "tests/test_capability_gateway_context_engine.py" in cmd
