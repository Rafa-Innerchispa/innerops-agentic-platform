"""Offline Producer checkpoint and production progress regressions."""
from unittest.mock import patch
import pytest
from inneros_core_runtime import production_director as pd

RESULT = {"sha256": "d" * 64, "duration_sec": 5.04, "size_bytes": 120000}

def production(state):
    return {"id": "prod-test", "status": "visuals", "config": {"scope": "full"}, "state": state}

def state_for_one(job=None):
    shot = {"chapter_index": 2, "shot_index": 2, "prompt": "test"}
    return {"plan": {"shots": [shot], "clips": []}, "wan_jobs": {"2_2": job} if job else {}}

def test_visual_progress_counts_receipts_not_wall_clock():
    shots = [{"chapter_index": 1, "shot_index": i} for i in range(1, 73)]
    jobs = {f"1_{i}": {"job_id": f"job-{i}", "result": RESULT.copy()} for i in range(1, 8)}
    jobs["1_8"] = {"job_id": "current", "result": None}
    state = {"plan": {"shots": shots}, "wan_jobs": jobs}
    assert pd._visual_counts(state) == (7, 72)
    with patch.object(pd, "_get", return_value=production(state)), patch.object(pd, "_studio", return_value={"job": {"status": "finished", "progress": 93, "result": RESULT}}), patch.object(pd, "_update") as update, patch.object(pd, "_event"):
        pd._wait_job("current", "prod-test", "VISUALS")
    assert update.call_args.kwargs["progress"] == pytest.approx(40 + 20 * 7 / 72)

@pytest.mark.parametrize("probe", [{"ok": False, "error": "timeout"}, {"job": {"status": "unknown"}}])
def test_unknown_state_never_submits_duplicate(probe):
    state = state_for_one({"job_id": "existing", "result": None})
    with patch.object(pd, "_stage"), patch.object(pd, "_studio", return_value=probe) as studio, patch.object(pd, "_update"):
        with pytest.raises(RuntimeError, match="wan_job_state_unverified"):
            pd._run_stage_visuals(production(state))
    assert studio.call_count == 1
    assert studio.call_args.args[0] == "GET"
    assert state["wan_jobs"]["2_2"]["job_id"] == "existing"

@pytest.mark.parametrize("probe", [{"job": {"status": "finished", "result": {}}}, {"job": {"status": "finished", "result": {"duration_sec": 5}}}])
def test_finished_without_receipt_never_duplicates(probe):
    state = state_for_one({"job_id": "existing", "result": None})
    with patch.object(pd, "_stage"), patch.object(pd, "_studio", return_value=probe) as studio, patch.object(pd, "_update"):
        with pytest.raises(RuntimeError, match="wan_result_unverified"):
            pd._run_stage_visuals(production(state))
    assert studio.call_count == 1
    assert studio.call_args.args[0] == "GET"

def test_adopt_finished_clip_and_complete_visuals():
    state = state_for_one({"job_id": "existing", "result": None})
    with patch.object(pd, "_stage"), patch.object(pd, "_studio", return_value={"job": {"status": "finished", "result": RESULT.copy()}}) as studio, patch.object(pd, "_update") as update:
        pd._run_stage_visuals(production(state))
    assert studio.call_count == 1
    assert state["plan"]["clips"] == ["job:existing"]
    assert pd._visual_counts(state) == (1, 1)
    assert state["active_job_id"] is None
    assert update.call_args.kwargs["progress"] == 60

def test_running_clip_adopted_without_resubmit():
    state = state_for_one({"job_id": "existing", "result": None})
    with patch.object(pd, "_stage"), patch.object(pd, "_studio", return_value={"job": {"status": "running"}}) as studio, patch.object(pd, "_wait_job", return_value={"result": RESULT.copy()}) as wait, patch.object(pd, "_update"):
        pd._run_stage_visuals(production(state))
    assert studio.call_count == 1
    wait.assert_called_once_with("existing", "prod-test", "VISUALS")
    assert state["plan"]["clips"] == ["job:existing"]

def test_only_terminal_failure_replaced():
    state = state_for_one({"job_id": "existing", "result": None})
    with patch.object(pd, "_stage"), patch.object(pd, "_studio", side_effect=[{"job": {"status": "failed"}}, {"job": {"id": "replacement"}}]) as studio, patch.object(pd, "_wait_job", return_value={"result": RESULT.copy()}), patch.object(pd, "_update"):
        pd._run_stage_visuals(production(state))
    assert [c.args[0] for c in studio.call_args_list] == ["GET", "POST"]
    assert state["plan"]["clips"] == ["job:replacement"]

def test_saved_valid_clip_reused_without_studio_call():
    state = state_for_one({"job_id": "existing", "result": RESULT.copy()})
    with patch.object(pd, "_stage"), patch.object(pd, "_studio") as studio, patch.object(pd, "_update"):
        pd._run_stage_visuals(production(state))
    studio.assert_not_called()
    assert state["plan"]["clips"] == ["job:existing"]

def test_status_exposes_verified_clips_instead_of_raw_job_percent(tmp_path):
    state = state_for_one({"job_id": "existing", "result": RESULT.copy()})
    with patch.object(pd, "DB_PATH", tmp_path / "isolated.sqlite3"), patch.object(pd, "_get", return_value=production(state)):
        pd.init_db()
        result = pd.production_status("prod-test")
    assert result["visual_progress"] == {"completed_clips": 1, "planned_clips": 1, "active_job_id": None, "basis": "verified_clip_receipts"}

def test_invalid_saved_receipt_not_regenerated():
    state = state_for_one({"job_id": "existing", "result": {"duration_sec": 5.04}})
    with patch.object(pd, "_stage"), patch.object(pd, "_studio") as studio, patch.object(pd, "_update"):
        with pytest.raises(RuntimeError, match="wan_result_unverified"):
            pd._run_stage_visuals(production(state))
    studio.assert_not_called()
