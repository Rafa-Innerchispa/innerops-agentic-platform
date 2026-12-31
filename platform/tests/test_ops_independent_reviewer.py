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


def test_stale_finished_headless_pid_does_not_skip_ag62():
    task = _coding_task()
    task["headless_execution_pid"] = 3004155
    task["headless_execution_finished_at"] = "2026-12-29T07:05:08.497914+00:00"
    assert oir.should_review(task) is True
    assessment = oir.assess_task(task)
    assert not any(
        (not c.get("ok")) and "ejecución_headless_activa" in str(c.get("detail") or "")
        for c in assessment.checks
    )


def test_live_headless_pid_skips_ag62():
    task = _coding_task()
    task["headless_execution_pid"] = 4242
    with mock.patch("inneros_core_runtime.process_liveness.pid_alive", return_value=True):
        assert oir.should_review(task) is False
        assessment = oir.assess_task(task)
    assert any("ejecución_headless_activa" in str(c.get("detail") or "") for c in assessment.checks)


def test_review_auto_applies_changes_not_pass():
    missing_tests = _coding_task()
    missing_tests["candidate_evidence"] = {"commit_sha": "a" * 40}
    complete = _coding_task()

    def find_one_factory(task):
        def find_one(q, proj=None):
            return dict(task) if q.get("task_id") == task["task_id"] else None

        return find_one

    submitted = []

    def submit(*args, **kwargs):
        submitted.append(kwargs.get("verdict") or (args[1] if len(args) > 1 else None))
        return {"ok": True, "verdict": kwargs.get("verdict")}

    fake_db = mock.Mock()
    fake_db.__getitem__ = lambda self, name: mock.Mock(find_one=find_one_factory(missing_tests), update_one=mock.Mock())
    with (
        mock.patch.object(oir.mongo_store, "get_db", return_value=fake_db),
        mock.patch.object(oir.otrc, "submit_review_verdict", side_effect=submit),
    ):
        out = oir.review_ops_task(missing_tests["task_id"], dry_run=False, apply_verdict=None)
    assert out["ok"] is True
    assert out.get("note") != "assessment_only"
    assert submitted and submitted[0] == otrc.VERDICT_CHANGES_REQUIRED

    submitted.clear()
    fake_db2 = mock.Mock()
    fake_db2.__getitem__ = lambda self, name: mock.Mock(find_one=find_one_factory(complete), update_one=mock.Mock())
    with (
        mock.patch.object(oir.mongo_store, "get_db", return_value=fake_db2),
        mock.patch.object(oir.otrc, "submit_review_verdict", side_effect=submit),
    ):
        out_pass = oir.review_ops_task(complete["task_id"], dry_run=False, apply_verdict=None)
    assert out_pass.get("note") == "assessment_only"
    assert submitted == []


def test_should_review_stops_after_three_changes():
    journal = [{"verdict": "CHANGES_REQUIRED", "reviewer_id": "AG-62"} for _ in range(3)]
    task = _coding_task(status="changes_required", review_attempt=3, review_journal=journal)
    assert oir.should_review(task) is False


def test_nested_checklist_pending_is_not_requeued_as_evidence():
    nested = "evidence_required_pendiente:" + ("x" * 80)
    task = _coding_task(
        payload={
            "execution_profile": "coding",
            "evidence_required": [nested, "pytest platform/tests/test_foo.py"],
            "review_checklist_pending": [nested, "faltan_test_results_estructurados_ok"],
            "owner_approval_required": True,
        },
        owner_authorized_at="2026-12-30T00:00:00+00:00",
    )
    assessment = oir.assess_task(task)
    assert not any("evidence_required_pendiente:evidence_required_pendiente" in str(c.get("detail") or "") for c in assessment.checks)
    assert assessment.recommended_verdict != otrc.VERDICT_BLOCKED
    blob_hits = [c for c in assessment.checks if "categoría_human_only" in str(c.get("detail") or "")]
    assert blob_hits == []


def test_build_canonical_a2a_card_ag62():
    from inneros_core_runtime.agents.canonical_profiles import build_canonical_a2a_card

    card = build_canonical_a2a_card("AG-62")
    assert card["metadata"]["agent_id"] == "AG-62"
    assert "Independent" in card["name"] or "Reviewer" in card["name"]