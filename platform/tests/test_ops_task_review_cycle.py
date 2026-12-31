from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import ops_task_review_cycle as otrc


def test_changes_required_preserves_status_not_completed():
    task = {
        "task_id": "ops_test_review",
        "status": "verification",
        "assignee": "cursor",
        "candidate_evidence": {"commit_sha": "a" * 40, "test_results": {"exit_code": 0, "ok": True}},
        "payload": {},
        "revision": 3,
    }
    store: dict = {}

    def find_one(q, proj=None):
        if q.get("task_id") == "ops_test_review":
            return dict(task)
        return None

    def update_one(q, upd):
        store["last"] = upd
        if "$set" in upd and "status" in upd["$set"]:
            task["status"] = upd["$set"]["status"]
        return mock.Mock(modified_count=1)

    fake_db = mock.Mock()
    fake_db.__getitem__ = lambda self, name: mock.Mock(find_one=find_one, update_one=update_one)

    with mock.patch.object(otrc.mongo_store, "get_db", return_value=fake_db):
        with mock.patch.object(otrc, "_notify_review_phase"):
            out = otrc.submit_review_verdict(
                "ops_test_review",
                verdict="CHANGES_REQUIRED",
                reviewer_id="chatgpt",
                findings="falta pytest estructurado",
            )
    assert out["ok"] is True
    assert out["status"] == "changes_required"
    assert out["preserved_commit_sha"] == "a" * 40
    assert task["status"] == "changes_required"


def test_authorize_review_continue_spawns_meta_and_clears_credit_pause():
    task = {
        "task_id": "ops_muse",
        "status": "changes_required",
        "assignee": "meta",
        "claim_token": "tok",
        "owner_authorized_at": "2026-12-29T00:00:00Z",
        "payload": {"credit_pause_until": "2026-12-29T07:31:37Z", "do_not_auto_dispatch": True},
        "headless_dispatch_attempts": 3,
        "review_retry_generation": 0,
        "credit_pause_until": "2026-12-29T07:31:37Z",
        "do_not_auto_dispatch": True,
    }
    store: dict = {}

    def find_one(q, proj=None):
        if q.get("task_id") == "ops_muse":
            return dict(task)
        return None

    def update_one(q, upd):
        store["last"] = upd
        if "$set" in upd:
            task.update(upd["$set"])
        return mock.Mock(modified_count=1)

    fake_db = mock.Mock()
    fake_db.__getitem__ = lambda self, name: mock.Mock(find_one=find_one, update_one=update_one)

    spawn = mock.Mock(return_value={"ok": True, "task_id": "ops_muse"})
    reopen = mock.Mock(return_value={"ok": True, "skipped": True})
    with mock.patch.object(otrc.mongo_store, "get_db", return_value=fake_db):
        with mock.patch(
            "inneros_core_runtime.ops_temporal_recovery.reopen_ops_temporal_execution",
            reopen,
        ):
            with mock.patch(
                "inneros_core_runtime.meta_headless_dispatch.spawn_headless_execute",
                spawn,
            ):
                with mock.patch(
                    "inneros_core_runtime.cursor_headless_dispatch.spawn_headless_execute"
                ) as cursor_spawn:
                    out = otrc.authorize_review_continue(
                        "ops_muse", actor="RAFAEL", spawn_headless=True
                    )
    assert out["ok"] is True
    assert out["provider"] == "meta"
    spawn.assert_called_once_with("ops_muse", force_retry=True)
    cursor_spawn.assert_not_called()
    reopen.assert_called_once()
    set_doc = store["last"]["$set"]
    assert set_doc["do_not_auto_dispatch"] is False
    assert set_doc["headless_dispatch_attempts"] == 0
    assert set_doc["review_verdict"] == "RETRY_AUTHORIZED"
    assert "credit_pause_until" not in (set_doc.get("payload") or {})


def test_fourth_changes_verdict_blocks_instead_of_looping():
    journal = [
        {"verdict": "CHANGES_REQUIRED", "reviewer_id": "AG-62"}
        for _ in range(3)
    ]
    task = {
        "task_id": "ops_loop",
        "status": "verification",
        "assignee": "cursor",
        "review_attempt": 3,
        "review_journal": journal,
        "candidate_evidence": {"commit_sha": "b" * 40},
        "payload": {},
        "revision": 9,
    }
    store: dict = {}

    def find_one(q, proj=None):
        return dict(task) if q.get("task_id") == "ops_loop" else None

    def update_one(q, upd):
        store["last"] = upd
        return mock.Mock(modified_count=1)

    fake_db = mock.Mock()
    fake_db.__getitem__ = lambda self, name: mock.Mock(find_one=find_one, update_one=update_one)
    with mock.patch.object(otrc.mongo_store, "get_db", return_value=fake_db):
        with mock.patch.object(otrc, "_notify_review_phase"):
            out = otrc.submit_review_verdict(
                "ops_loop",
                verdict="CHANGES_REQUIRED",
                reviewer_id="AG-62",
                findings="faltan tests",
            )
    assert out["ok"] is True
    assert out["verdict"] == "BLOCKED"
    assert store["last"]["$set"]["status"] == "blocked"
    assert "review_attempts_exhausted" in store["last"]["$set"]["review_findings"]


def test_authorize_review_continue_refuses_after_three():
    task = {
        "task_id": "ops_loop",
        "status": "changes_required",
        "assignee": "cursor",
        "review_retry_generation": 3,
        "payload": {},
    }

    def find_one(q, proj=None):
        return dict(task) if q.get("task_id") == "ops_loop" else None

    fake_db = mock.Mock()
    fake_db.__getitem__ = lambda self, name: mock.Mock(find_one=find_one, update_one=mock.Mock())
    with mock.patch.object(otrc.mongo_store, "get_db", return_value=fake_db):
        out = otrc.authorize_review_continue("ops_loop", actor="RAFAEL", spawn_headless=False)
    assert out["ok"] is False
    assert out["error"] == "review_attempts_exhausted"