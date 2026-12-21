from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import ops_independent_reviewer as oir
from inneros_core_runtime import ops_task_review_cycle as otrc


def _coding_task(**overrides):
    base = {
        "task_id": "ops_test_reviewer",
        "status": "verification",
        "task_class": "coding",
        "assignee": "cursor",
        "payload": {"execution_profile": "coding"},
        "candidate_evidence": {
            "commit_sha": "d" * 40,
            "test_results": {"exit_code": 0, "ok": True},
        },
    }
    base.update(overrides)
    return base


def test_assess_pass_when_evidence_complete():
    assessment = oir.assess_task(_coding_task())
    assert assessment.recommended_verdict == otrc.VERDICT_PASS
    assert assessment.confidence >= 0.88


def test_assess_changes_when_missing_tests():
    task = _coding_task()
    task["candidate_evidence"] = {"commit_sha": "a" * 40}
    assessment = oir.assess_task(task)
    assert assessment.recommended_verdict == otrc.VERDICT_CHANGES_REQUIRED
    assert any("test_results" in f for f in assessment.findings.split(";"))


def test_parse_message_ops_id():
    tid, scan = oir.parse_message("revisar ops_3d72a497fe48 por favor")
    assert tid == "ops_3d72a497fe48"
    assert scan is False
    tid2, scan2 = oir.parse_message("")
    assert tid2 is None and scan2 is True


def test_review_ops_task_dry_run_no_mongo_write():
    task = _coding_task()

    def find_one(q, proj=None):
        return dict(task) if q.get("task_id") == task["task_id"] else None

    fake_db = mock.Mock()
    fake_db.__getitem__ = lambda self, name: mock.Mock(find_one=find_one, update_one=mock.Mock())

    with mock.patch.object(oir.mongo_store, "get_db", return_value=fake_db):
        out = oir.review_ops_task(task["task_id"], dry_run=True, apply_verdict=False)
    assert out["ok"] is True
    assert out["note"] == "assessment_only"
    assert out["assessment"]["recommended_verdict"] == otrc.VERDICT_PASS


def test_build_canonical_a2a_card_ag62():
    from inneros_core_runtime.agents.canonical_profiles import build_canonical_a2a_card

    card = build_canonical_a2a_card("AG-62")
    assert card["metadata"]["agent_id"] == "AG-62"
    assert "Independent" in card["name"] or "Reviewer" in card["name"]