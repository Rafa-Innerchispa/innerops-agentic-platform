"""Guards: fast lane must not auto-certify product by default."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from inneros_core_runtime import ops_verification_fast_lane as fl


def test_excluded_task_skipped(monkeypatch) -> None:
    monkeypatch.setattr(fl, "_db", lambda: MagicMock())
    out = fl.repair_delivery_lane("ops_9914b601d533")
    assert out.get("skipped") == "excluded_task"


def test_env_bool_defaults() -> None:
    assert fl._fast_lane_may_certify() is False
    assert fl._fast_lane_may_provisional() is False
    assert fl._env_bool("INNEROS_FAST_LANE_SIMPLIFY_REQUIREMENTS", False) is False


def test_try_finalize_does_not_certify_without_flags(monkeypatch) -> None:
    monkeypatch.setattr(
        fl,
        "repair_delivery_lane",
        lambda *a, **k: {"ok": True, "task_id": "ops_x", "mode": "repair_only", "status": "verification"},
    )
    out = fl.try_finalize_task("ops_x")
    assert out.get("certify") == "disabled_by_policy"


def test_blocking_supervisor() -> None:
    assert fl._blocking_supervisor_state({"review_last_verdict": "CHANGES_REQUIRED"}) == "CHANGES_REQUIRED"
    assert fl._blocking_supervisor_state({"completion_certification": "REVIEW_REOPENED"}) == "REVIEW_REOPENED"
    assert fl._blocking_supervisor_state({}) is None