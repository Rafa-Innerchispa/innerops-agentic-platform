from __future__ import annotations

import sys
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import ops_task_admission as ota


def test_e2e_canary_not_home_runtime_despite_ntfy_in_objective():
    task = {
        "title": "[E2E/cola] Canario cola owner → Antigravity Intel",
        "objective": "Comprobar ntfy / InnerOS Push y claim Antigravity en Intel",
        "task_class": "verification",
        "execution_lane": "antigravity_interactive",
        "assignee": "antigravity",
        "correlation_id": "E2E-QUEUE-CANARY-20261202",
    }
    out = ota.normalize_ops_admission(task)
    assert out.get("admission_normalized") == "queue_e2e_canary"
    assert out["task_class"] == "verification"
    assert out["execution_lane"] == "antigravity_interactive"
    assert out["payload"]["worktree_required"] is False


def test_ghostbridge_video_not_home_runtime():
    task = {
        "title": "Video GhostBridge Devpost",
        "objective": "FFmpeg Playwright 1080p en Rafa-Innerchispa/ghostbridge-kiroween-2026",
        "task_class": "coding",
        "execution_lane": "antigravity_interactive",
        "assignee": "antigravity",
        "repo": "Rafa-Innerchispa/ghostbridge-kiroween-2026",
    }
    out = ota.normalize_ops_admission(task)
    assert out.get("admission_normalized") != "home_runtime_ops_no_repo"
    assert out.get("payload", {}).get("bounded_verify_policy") == "skip_generic_pytest"