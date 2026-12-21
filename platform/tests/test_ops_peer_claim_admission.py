"""Peer defer + admission tras autorización owner."""

from __future__ import annotations

from inneros_core_runtime.ops_auto_claim_admission import claim_admission


def test_do_not_auto_dispatch_blocks_without_owner_auth() -> None:
    task = {
        "task_id": "ops_x",
        "assignee": "antigravity",
        "status": "awaiting_antigravity_claim",
        "do_not_auto_dispatch": True,
    }
    out = claim_admission(task, provider="antigravity", ready=True)
    assert out["eligible"] is False
    assert out["reason"] == "manual_dispatch_only"


def test_do_not_auto_dispatch_allows_claim_after_owner_auth() -> None:
    task = {
        "task_id": "ops_y",
        "assignee": "antigravity",
        "status": "awaiting_antigravity_claim",
        "do_not_auto_dispatch": True,
        "owner_authorized_at": "2026-12-01T00:00:00+00:00",
        "owner_authorization_channel": "inneros_push",
    }
    out = claim_admission(task, provider="antigravity", ready=True)
    assert out["eligible"] is True
    assert out["reason"] == "ready_for_claim"