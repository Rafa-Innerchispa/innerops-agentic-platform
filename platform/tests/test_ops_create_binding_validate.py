from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import ops_bounded_verify as obv
from inneros_core_runtime import ops_create_binding_validate as ocbv
from inneros_core_runtime import interactive_ops_runner as ior
from inneros_core_runtime import ops_task_admission as ota


def test_canonicalize_bare_platform_slug():
    assert (
        ocbv.canonicalize_repo_ref("innerops-agentic-platform")
        == "Rafa-Innerchispa/innerops-agentic-platform"
    )


def test_github_capability_skips_worktree_binding():
    task = {
        "title": "P0 REGRESIÓN MCP github.repo.create",
        "objective": "restaurar capability_gateway_github",
        "task_class": "coding",
        "execution_lane": "antigravity_interactive",
        "assignee": "antigravity",
    }
    task = ota.normalize_ops_admission(task)
    assert ocbv.requires_worktree_binding(task) is False
    out = ocbv.validate_ops_binding(task)
    assert out["ok"] is True


@mock.patch.object(ocbv, "_repo_registry_check", return_value=None)
def test_coding_repo_canonicalized_before_validate(_registry):
    task = {
        "title": "Revenue gate",
        "objective": "Ajustar admission",
        "task_class": "coding",
        "execution_lane": "antigravity_interactive",
        "repo": "innerops-agentic-platform",
        "assignee": "antigravity",
    }
    out = ocbv.validate_ops_binding(task)
    assert out["ok"] is True
    assert out["task"]["repo"] == "Rafa-Innerchispa/innerops-agentic-platform"


@mock.patch.object(ocbv, "_repo_registry_check", return_value="repo_not_allowlisted")
def test_non_allowlisted_repo_blocked_early(_registry):
    task = {
        "title": "GhostBridge patch",
        "task_class": "coding",
        "execution_lane": "internal",
        "repo": "Rafa-Innerchispa/inneros-buildings-access-one",
        "assignee": "antigravity",
    }
    out = ocbv.validate_ops_binding(task)
    assert out["ok"] is False
    assert out["blockers"][0]["code"] == "repo_not_allowlisted"


def test_infer_repo_ignores_narrative_slug():
    task = {
        "objective": (
            "Menciona Rafa-Innerchispa/inneros-buildings-access-one en el texto "
            "pero el repo real es https://github.com/Rafa-Innerchispa/ghostbridge-kiroween-2026"
        ),
        "title": "[Home/Owner] luces",
    }
    inferred = ior._infer_repo_from_task(task)
    assert inferred == "Rafa-Innerchispa/ghostbridge-kiroween-2026"


def test_infer_repo_prefers_repo_line():
    task = {
        "objective": (
            "repo: Rafa-Innerchispa/inneros-autonomous-msp\n"
            "Contexto con Rafa-Innerchispa/ghostbridge-kiroween-2026"
        ),
    }
    assert ior._infer_repo_from_task(task) == "Rafa-Innerchispa/inneros-autonomous-msp"


def test_platform_verify_detection_product_worktree(tmp_path: Path):
    cmd = obv.resolve_bounded_verify_command(
        {"title": "AWS MSP", "payload": {"required_ids": ["aws_msp.lab_x"]}},
        platform_python="/usr/bin/python3",
    )
    assert cmd
    assert obv.platform_test_paths_missing_in_worktree(cmd, tmp_path) is True


def test_home_runtime_no_repo_binding():
    task = {
        "title": "Encender comedor",
        "objective": "Home Assistant sin github",
        "task_class": "coding",
        "execution_lane": "antigravity_interactive",
        "assignee": "antigravity",
    }
    task = ota.normalize_ops_admission(task)
    out = ocbv.validate_ops_binding(task)
    assert out["ok"] is True
    assert ocbv.requires_worktree_binding(task) is False