"""Hermetic tests for safe Google Drive DR retention planner (ops_2632ca6388a8)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "dr_drive_retention.py"
_SPEC = importlib.util.spec_from_file_location("dr_drive_retention", _SCRIPT)
assert _SPEC and _SPEC.loader
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


def test_retention_keeps_3_daily_1_distinct_weekly_1_distinct_monthly_and_ignores_other_files() -> None:
    entries = [
        {"Name": "disaster_recovery_20270101_013001.tar.gz", "Size": 45 * 1024**3, "ModTime": "2027-01-01T03:57:00Z"},
        {"Name": "disaster_recovery_20261231_013001.tar.gz", "Size": 44 * 1024**3, "ModTime": "2026-12-31T03:50:00Z"},
        {"Name": "disaster_recovery_20261230_013001.tar.gz", "Size": 43 * 1024**3, "ModTime": "2026-12-30T03:45:00Z"},
        {"Name": "disaster_recovery_20261229_013001.tar.gz", "Size": 42 * 1024**3, "ModTime": "2026-12-29T03:40:00Z"},
        {"Name": "disaster_recovery_20261220_013001.tar.gz", "Size": 40 * 1024**3, "ModTime": "2026-12-20T03:30:00Z"},
        {"Name": "disaster_recovery_20261115_013001.tar.gz", "Size": 35 * 1024**3, "ModTime": "2026-11-15T03:20:00Z"},
        {"Name": "disaster_recovery_20261010_013001.tar.gz", "Size": 30 * 1024**3, "ModTime": "2026-10-10T03:10:00Z"},
        {"Name": "README_DO_NOT_TOUCH.txt", "Size": 1024, "ModTime": "2026-06-10T00:00:00Z"},
    ]
    plan = _MOD.plan_retention(entries, keep_daily=3, keep_weekly=1, keep_monthly=1)
    assert plan["ok"] is True
    assert plan["ignored_non_dr_files"] == 1
    assert plan["keep_count"] == 5
    assert plan["prune_count"] == 2
    assert plan["keep"]["daily"] == [
        "disaster_recovery_20270101_013001.tar.gz",
        "disaster_recovery_20261231_013001.tar.gz",
        "disaster_recovery_20261230_013001.tar.gz",
    ]
    assert plan["keep"]["weekly"] == ["disaster_recovery_20261220_013001.tar.gz"]
    assert plan["keep"]["monthly"] == ["disaster_recovery_20261115_013001.tar.gz"]
    assert "README_DO_NOT_TOUCH.txt" not in plan["prune_candidates"]
    assert plan["reclaimable_gb"] == 72.0
