"""Regression for ops_ce93759f7dbc: local Dev Swarm coding must not be demoted to email_ops_backlog."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import execution_binding as eb
from inneros_core_runtime import ops_create_binding_validate as ocbv
from inneros_core_runtime import ops_task_admission as ota
from raphiia_openai import dev_swarm_scheduler as scheduler


def _amd_coding_outlook_fixture() -> dict:
    """Synthetic ops_ce93759f7dbc shape: coding on AMD local_dev_swarm with Outlook in scope."""
    return {
        "task_id": "ops_ce93759f7dbc",
        "status": "proposed",
        "assignee": "dev_swarm",
        "preferred_provider": "dev_swarm",
        "execution_lane": "local_dev_swarm",
        "task_class": "coding",
        "priority": "p0",
        "related_project": "innerops-agentic-platform",
        "repo": "Rafa-Innerchispa/innerops-agentic-platform",
        "title": "Reparar integración Outlook IMAP sin leer correo real",
        "checklist": [
            "Implementar patch en platform/services/swarm_os/tools/email_providers.py",
            "Añadir prueba con fixture sintético; no usar buzón real del owner",
        ],
        "payload": {"execution_profile": "coding", "admission_profile_override": "coding"},
        "tags": ["local_dev_swarm"],
    }


def test_coding_with_outlook_mentions_not_email_ops_backlog() -> None:
    task = _amd_coding_outlook_fixture()
    assert scheduler.classify_coordination_backlog_task(task) is None
    with mock.patch.object(
        scheduler.local_execution_plane, "repo_policy_status", return_value={"ok": True, "write_scope": "trusted"}
    ):
        ok, reason, repo = scheduler._eligible_reason(task)
    assert ok is True
    assert reason == "eligible"
    assert repo == "Rafa-Innerchispa/innerops-agentic-platform"


def test_genuine_email_task_still_email_ops_backlog() -> None:
    task = {
        "task_id": "ops_genuine_email",
        "status": "proposed",
        "assignee": "ralfia",
        "priority": "normal",
        "task_class": "business_ops",
        "correlation_id": "email:mail_fixture_synthetic",
        "from_agent": "AG-38",
        "title": "[Correo/AG-38] Request For Quotation#214",
        "checklist": ["Revisar evidencia extraida", "document_type: cotizacion_propuesta"],
    }
    assert scheduler.classify_coordination_backlog_task(task) == "email_ops_backlog"


@mock.patch.object(ocbv, "_repo_registry_check", return_value=None)
def test_existing_repo_binding_validates(_registry) -> None:
    task = _amd_coding_outlook_fixture()
    out = ocbv.validate_ops_binding(task)
    assert out["ok"] is True
    assert out["task"]["repo"] == "Rafa-Innerchispa/innerops-agentic-platform"


@mock.patch.object(ocbv, "_repo_registry_check", return_value="repo_not_allowlisted")
def test_unauthorized_repo_blocked_without_duplicating_ops(_registry) -> None:
    task = {
        **_amd_coding_outlook_fixture(),
        "task_id": "ops_unauthorized_repo",
        "repo": "Rafa-Innerchispa/inneros-buildings-access-one",
    }
    out = ocbv.validate_ops_binding(task)
    assert out["ok"] is False
    assert out["blockers"][0]["code"] == "repo_not_allowlisted"


def test_new_project_missing_repo_stays_needs_metadata() -> None:
    task = {
        "task_id": "ops_new_project",
        "status": "proposed",
        "assignee": "dev_swarm",
        "execution_lane": "local_dev_swarm",
        "task_class": "coding",
        "title": "Bootstrap nuevo microservicio inventario",
        "checklist": ["Registrar proyecto en project_runtime_registry antes de worktree"],
    }
    bucket = scheduler.classify_coordination_backlog_task(task)
    assert bucket == "needs_repo_metadata"


def test_email_ops_hijack_repair_restores_local_dev_swarm() -> None:
    hijacked = {
        **_amd_coding_outlook_fixture(),
        "status": "blocked",
        "task_class": "operational",
        "execution_lane": "agent_ops",
        "do_not_auto_dispatch": True,
        "claim_error": "repo_not_allowlisted",
        "cleanup_bucket": "email_ops_backlog",
        "coordination_bucket": "email_ops_backlog",
    }
    assert scheduler.classify_coordination_backlog_task(hijacked) == "needs_admission_repair"
    patch = ota.repair_misclassified_task(hijacked)
    assert patch is not None
    assert patch["admission_repair_reason"] == "coordination_hygiene_email_ops_hijack"
    assert patch["task_class"] == "coding"
    assert patch["execution_lane"] == "local_dev_swarm"
    assert patch["dev_swarm_retry_requested"] is True


@mock.patch.object(ocbv, "_repo_registry_check", return_value=None)
def test_binding_recovery_clears_dispatch_gate(_registry) -> None:
    task = {
        "task_id": "ops_ce93759_bind_recover",
        "assignee": "dev_swarm",
        "preferred_provider": "dev_swarm",
        "execution_lane": "local_dev_swarm",
        "task_class": "coding",
        "status": "blocked",
        "repo": "Rafa-Innerchispa/innerops-agentic-platform",
        "do_not_auto_dispatch": True,
        "claim_error": "repo_not_allowlisted",
        "binding_blockers": [{"code": "repo_not_allowlisted"}],
        "payload": {
            "do_not_auto_dispatch": True,
            "binding_validation": {
                "ok": False,
                "executable": False,
                "blockers": [{"code": "repo_not_allowlisted"}],
            },
        },
    }
    proj = eb.live_claim_projection_updates(task)
    assert proj["$set"]["do_not_auto_dispatch"] is False
    assert proj["$set"]["claim_error"] == ""
    assert proj["$unset"]["binding_blockers"] == ""


def test_amd_local_fallback_provider_tag_eligible() -> None:
    task = {
        "task_id": "ops_amd_fallback",
        "status": "proposed",
        "assignee": "dev_swarm",
        "preferred_provider": "local-amd-5",
        "execution_lane": "local_dev_swarm",
        "task_class": "coding",
        "repo": "Rafa-Innerchispa/innerops-agentic-platform",
        "title": "Fallback Intel cuando GPU ocupada — patch scheduler",
        "checklist": ["Implementar degrade path en local_model_router"],
    }
    assert ota.preserves_dev_swarm_development_intent(task) is True
    with mock.patch.object(
        scheduler.local_execution_plane, "repo_policy_status", return_value={"ok": True, "write_scope": "trusted"}
    ):
        ok, reason, _repo = scheduler._eligible_reason(task)
    assert ok is True
    assert reason == "eligible"