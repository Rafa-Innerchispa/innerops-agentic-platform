from __future__ import annotations

import sys
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import ops_execution_class as oec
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


def test_creatorcore_video_mentions_stay_coding_cursor_not_delivery_media():
    """Regression: 'video' in objective must not force Antigravity media verify on Cursor OPS."""
    task = {
        "title": "CreatorCore P0: recuperar contratos MCP e integrar producción audiovisual con GPU",
        "objective": (
            "Restaurar MCP en inneros-agentic-platform; pipelines video/GPU en producción; "
            "pytest y worktree; sin Devpost FFmpeg."
        ),
        "task_class": "coding",
        "execution_lane": "cursor_interactive",
        "assignee": "cursor",
        "correlation_id": "CREATORCORE-RECOVERY-20261221",
        "repo": "Rafa-Innerchispa/inneros-agentic-platform",
    }
    assert oec.is_delivery_media_task(task) is False
    out = ota.normalize_ops_admission(task)
    assert out.get("admission_normalized", "").startswith("agentic_coding")
    assert out["payload"].get("bounded_verify_policy") == "pytest"
    assert out["payload"].get("execution_profile") == "coding"


def test_delivery_media_false_positive_repair_patch():
    task = {
        "task_id": "ops_test_creatorcore",
        "assignee": "cursor",
        "task_class": "coding",
        "execution_lane": "cursor_interactive",
        "title": "CreatorCore MCP recovery",
        "objective": "contratos MCP y video pipeline en platform",
        "admission_normalized": "delivery_media_antigravity",
        "payload": {
            "execution_profile": "delivery_media",
            "bounded_verify_policy": "skip_generic_pytest",
        },
    }
    patch = ota.repair_misclassified_task(task)
    assert patch is not None
    assert patch["payload"]["execution_profile"] == "coding"
    assert patch["admission_repair_reason"] == "delivery_media_keyword_false_positive"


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


def test_rescue_ops_0acba9c44dba_maps_coordination_slug_to_platform_repo():
    """Regression: inneros-coordination slug on repo field must map to innerops-agentic-platform."""
    task = {
        "task_id": "ops_0acba9c44dba",
        "status": "blocked",
        "revision": 2,
        "repo": "Rafa-Innerchispa/inneros-coordination",
        "claim_error": "repo_not_allowlisted",
        "correlation_id": "msg_85a9831d908188af",
    }
    patch = ota.repair_misclassified_task(task)
    assert patch is not None
    assert patch["repo"] == "Rafa-Innerchispa/innerops-agentic-platform"
    assert patch["admission_repair_reason"] == "coordination_project_slug_maps_platform"
    assert patch["claim_error"] == ""


def test_rescue_ops_ce93759f7dbc_clears_email_ops_backlog_for_health_os():
    task = {
        "task_id": "ops_ce93759f7dbc",
        "status": "waiting_for_binding",
        "revision": 2,
        "assignee": "dev_swarm",
        "project_id": "health-os",
        "repo": "Rafa-Innerchispa/health-os",
        "coordination_bucket": "email_ops_backlog",
        "task_class": "operational",
        "admission_normalized": "agentic_coding_dev_swarm",
        "title": "Health OS — MVP local e importador documental privado",
        "checklist": ["Importador Outlook delegado solo lectura", "Bóveda cifrada exclusiva del propietario"],
    }
    assert oec.preserves_product_coding_despite_email_keywords(task, task["title"])
    patch = ota.repair_misclassified_task(task)
    assert patch is not None
    assert patch["coordination_bucket"] == "admission_repaired"
    assert patch["admission_repair_reason"] == "email_keyword_false_positive_product_coding"
    assert patch["execution_lane"] == "local_dev_swarm"
    assert patch["task_class"] == "coding"