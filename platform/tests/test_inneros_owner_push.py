from __future__ import annotations

import os

import pytest


def test_sign_and_verify_decision(monkeypatch):
    monkeypatch.setenv("INNEROS_OWNER_PUSH_SECRET", "test-secret-inneros")
    from inneros_core_runtime.owner_push_tokens import sign_decision, verify_decision

    t = sign_decision(task_id="ops_abc", nonce="n1", decision="approve")
    assert verify_decision(task_id="ops_abc", nonce="n1", decision="approve", token=t)
    assert not verify_decision(task_id="ops_abc", nonce="n1", decision="cancel", token=t)


def test_ntfy_not_configured_without_url(monkeypatch):
    monkeypatch.delenv("INNEROS_NTFY_URL", raising=False)
    from inneros_core_runtime.notifications import inneros_ntfy_client as ntfy

    monkeypatch.setenv("INNEROS_NTFY_URL", "")
    # empty url -> not configured
    out = ntfy.publish("hi")
    assert out.get("ok") is False


def test_approve_returns_ok_when_claim_raises(monkeypatch):
    from inneros_core_runtime import interactive_ops_orchestrator as ioo
    from inneros_core_runtime import ops_durable_review_loop as odrl
    from inneros_core_runtime import ops_owner_decision_registry as decisions
    from inneros_core_runtime import owner_push_decide as opd
    from inneros_core_runtime import owner_push_history as inbox

    monkeypatch.setattr(opd, "verify_decision", lambda **_k: True)
    monkeypatch.setattr(decisions, "consume_decision", lambda **_k: {"ok": True})
    monkeypatch.setattr(inbox, "record_decision", lambda **_k: None)
    monkeypatch.setattr(odrl, "owner_approve_resume_same_task", lambda *_a, **_k: {"ok": False})

    def _boom(*_a, **_k):
        raise AttributeError(
            "module 'inneros_core_runtime.durable_coordination_spine' has no attribute "
            "ensure_task_workflow_then_signal"
        )

    monkeypatch.setattr(ioo, "owner_order_execute", _boom)

    class _Col:
        def find_one(self, *_a, **_k):
            return {"task_id": "ops_581d", "assignee": "meta", "status": "awaiting_meta_claim"}

    class _Db:
        def __getitem__(self, _name):
            return _Col()

    monkeypatch.setattr("raphiia_openai.mongo_store.get_db", lambda: _Db())

    out = opd.apply_owner_push_decision(
        task_id="ops_581d",
        nonce="n1",
        decision="approve",
        token="t",
    )
    assert out["ok"] is True
    assert out["decision_applied"] is True
    assert out["authorize_ok"] is False
    assert "ensure_task_workflow_then_signal" in str((out.get("authorize") or {}).get("detail") or "")


def test_cancel_closes_mongo_even_if_temporal_signal_fails(monkeypatch):
    from inneros_core_runtime import cursor_ops_runner as cor
    from inneros_core_runtime import ops_owner_decision_registry as decisions
    from inneros_core_runtime import owner_push_decide as opd
    from inneros_core_runtime import owner_push_history as inbox

    monkeypatch.setattr(opd, "verify_decision", lambda **_k: True)
    monkeypatch.setattr(decisions, "consume_decision", lambda **_k: {"ok": True})
    monkeypatch.setattr(inbox, "record_decision", lambda **_k: None)

    cancelled = []

    def _cancel(task_id, **kwargs):
        cancelled.append(task_id)
        return {"ok": True, "task_id": task_id, "status": "cancelled", "evicted": True}

    monkeypatch.setattr(cor, "cancel_ops_task", _cancel)

    class _Col:
        def find_one(self, *_a, **_k):
            return {"task_id": "ops_444b", "status": "claimed", "claim_token": "tok"}

    class _Db:
        def __getitem__(self, _name):
            return _Col()

    monkeypatch.setattr("raphiia_openai.mongo_store.get_db", lambda: _Db())

    def _boom(*_a, **_k):
        raise RuntimeError("temporal_down")

    monkeypatch.setattr(
        "inneros_core_runtime.durable_coordination_spine.signal_task_workflow",
        _boom,
    )

    out = opd.apply_owner_push_decision(
        task_id="ops_444b",
        nonce="n1",
        decision="cancel",
        token="t",
    )
    assert out["ok"] is True
    assert out["decision"] == "cancel"
    assert cancelled == ["ops_444b"]
    assert out["cancelled"]["status"] == "cancelled"
    assert out["temporal"]["ok"] is False


def test_inneros_primary_default(monkeypatch):
    monkeypatch.delenv("NOTIFY_OPS_PRIMARY", raising=False)
    monkeypatch.setenv("NOTIFY_OPS_INNEROS_PUSH", "1")
    from inneros_core_runtime.notifications import inneros_owner_push as iop

    assert iop.is_primary() is True