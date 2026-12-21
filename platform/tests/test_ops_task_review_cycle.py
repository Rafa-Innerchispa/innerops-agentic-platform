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