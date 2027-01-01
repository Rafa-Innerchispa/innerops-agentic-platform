"""Coordination stalls: mismatched lanes, missing InnerOS repo, preflight credit burn."""
from __future__ import annotations

from unittest import mock

from inneros_core_runtime import execution_binding as eb
from inneros_core_runtime import ops_credit_guard as ocg
from inneros_core_runtime import ops_create_binding_validate as ocbv
from inneros_core_runtime import ops_execution_coherence as oec
from inneros_core_runtime import ops_headless_execution_policy as ohp
from inneros_core_runtime.ops_auto_claim_admission import claim_admission


def test_kiro_keeps_own_lane_when_handoff_left_cursor_interactive() -> None:
    binding = eb.resolve_execution_binding(
        {
            "task_id": "ops_eefde524bfd6",
            "assignee": "kiro",
            "preferred_provider": "kiro",
            "execution_lane": "cursor_interactive",
            "do_not_auto_dispatch": False,
            "repo": "Rafa-Innerchispa/innerops-agentic-platform",
        }
    )
    assert binding["error"] != "execution_binding_unresolved"
    assert binding["status"] == "awaiting_kiro_claim"
    assert binding["execution_lane"] == "kiro_interactive"


def test_inneros_mcp_coding_infers_platform_repo() -> None:
    task = {
        "task_id": "ops_c8e634c68282",
        "title": "InnerOS — Exponer Access One y contrato extensible Second Brain mediante MCP Gateway",
        "objective": "acceso gobernado desde ChatGPT al catálogo MCP existente",
        "task_class": "coding",
        "assignee": "cursor",
        "related_project": "InnerOS / Access One / Second Brain",
        "payload": {"avoid_active_access_one_conflicts": True},
    }
    with mock.patch.object(ocbv, "_repo_registry_check", return_value=None):
        out = ocbv.validate_ops_binding(task)
    assert out["ok"] is True
    assert out["task"]["repo"] == oec.INNEROS_PLATFORM_REPO


def test_does_not_invent_access_one_product_repo() -> None:
    task = {
        "title": "Access One P0 — cierre operativo Baires",
        "objective": "EC10 ZKTeco en inneros-buildings-access-one",
        "task_class": "coding",
        "assignee": "codex",
    }
    assert oec.infer_coordination_repo(task) is None


@mock.patch.object(ocbv, "_repo_registry_check", return_value=None)
def test_overlay_clears_missing_repo_after_inneros_infer(_registry) -> None:
    overlaid = eb.overlay_live_binding(
        {
            "task_id": "ops_c8e6",
            "assignee": "cursor",
            "status": "blocked",
            "task_class": "coding",
            "title": "InnerOS MCP Gateway Second Brain",
            "binding_blockers": [{"code": "missing_repo_binding"}],
            "payload": {
                "avoid_active_access_one_conflicts": True,
                "binding_validation": {"ok": False, "blockers": [{"code": "missing_repo_binding"}]},
            },
        }
    )
    assert overlaid.get("repo") == oec.INNEROS_PLATFORM_REPO
    assert "binding_blockers" not in overlaid
    assert overlaid["payload"]["binding_validation"]["ok"] is True


def test_preflight_failure_does_not_consume_bounded_attempt() -> None:
    task = {
        "task_id": "ops_65a1",
        "assignee": "antigravity",
        "bounded_model_attempts": 0,
        "payload": {},
    }
    patch = ocg.pause_patch_after_failure(
        task, error_code="worktree_contamination_preflight_failed"
    )
    assert patch["bounded_model_attempts"] == 0
    assert patch["do_not_auto_dispatch"] is True
    assert patch.get("claim_error") == "worktree_contamination_preflight_failed"
    assert patch.get("status") != "blocked"


def test_quota_exhaustion_does_not_look_like_a_model_attempt() -> None:
    patch = ocg.pause_patch_after_failure(
        {"payload": {}, "bounded_model_attempts": 0},
        error_code="resource_provider_allowance_exhausted",
    )
    assert patch["bounded_model_attempts"] == 0
    assert patch["do_not_auto_dispatch"] is True


def test_real_bounded_failure_still_counts() -> None:
    patch = ocg.pause_patch_after_failure({"payload": {}}, error_code="bounded_failed")
    assert patch["bounded_model_attempts"] == 1
    assert patch["credit_pause_until"]


def test_cursor_interactive_never_auto_headless_after_owner_auth() -> None:
    task = {
        "task_id": "ops_eefde",
        "status": "in_progress",
        "assignee": "cursor",
        "claim_token": "tok",
        "owner_authorized_at": "2026-12-31T17:59:38+00:00",
        "payload": {"interaction_mode": "autonomous"},
        "execution_lane": "cursor_interactive",
        "do_not_auto_dispatch": False,
    }
    assert ohp.headless_denial(task, provider="cursor") == "interactive_lane"


def test_allowance_exhausted_parks_headless_and_auto_claim() -> None:
    task = {
        "task_id": "ops_eefde",
        "status": "awaiting_cursor_claim",
        "assignee": "cursor",
        "owner_authorized_at": "2026-12-31T17:59:38+00:00",
        "claim_token": "tok",
        "execution_lane": "cursor_headless",
        "headless_last_result": {"error": "resource_provider_allowance_exhausted"},
        "claim_error": "resource_provider_allowance_exhausted",
    }
    assert ohp.headless_denial(task, provider="cursor") == "resource_provider_allowance_exhausted"
    admission = claim_admission(task, provider="cursor", ready=True)
    assert admission["eligible"] is False


def test_reassign_waiting_refuses_access_one_codex() -> None:
    coll = mock.MagicMock()
    coll.find_one.return_value = {
        "task_id": "ops_dc9682681dbc",
        "status": "awaiting_codex_claim",
        "assignee": "codex",
        "repo": "Rafa-Innerchispa/inneros-buildings-access-one",
    }
    db = mock.MagicMock()
    db.__getitem__.return_value = coll
    out = oec.reassign_waiting_executor(
        "ops_dc9682681dbc", "cursor", db=db, reason="steal"
    )
    assert out["ok"] is False
    assert out["error"] == "access_one_codex_protected"
    coll.update_one.assert_not_called()


def test_reassign_waiting_aligns_lane() -> None:
    coll = mock.MagicMock()
    coll.find_one.return_value = {
        "task_id": "ops_eefde524bfd6",
        "status": "awaiting_ide_claim",
        "assignee": "kiro",
        "preferred_provider": "kiro",
        "execution_lane": "cursor_interactive",
        "repo": "Rafa-Innerchispa/innerops-agentic-platform",
        "payload": {},
    }
    db = mock.MagicMock()
    db.__getitem__.return_value = coll
    out = oec.reassign_waiting_executor(
        "ops_eefde524bfd6", "cursor", db=db, reason="owner asked Cursor to finish"
    )
    assert out["ok"] is True
    assert out["to_provider"] == "cursor"
    assert out["execution_lane"] == "cursor_interactive"
    set_doc = coll.update_one.call_args[0][1]["$set"]
    assert set_doc["execution_lane"] == "cursor_interactive"
    assert set_doc["do_not_auto_dispatch"] is True
    assert set_doc["assignee"] == "cursor"


def test_handoff_does_not_keep_source_preferred_model() -> None:
    fields = oec.aligned_executor_fields(
        {
            "assignee": "cursor",
            "preferred_model": "composer-2.5-fast",
            "effective_model": "composer-2.5-fast",
            "execution_lane": "cursor_interactive",
            "payload": {"preferred_model": "composer-2.5-fast"},
        },
        to_provider="kiro",
    )
    assert fields["assignee"] == "kiro"
    assert fields["execution_lane"] == "kiro_interactive"
    assert fields["runner"] == "kiro_interactive"
    assert "composer" not in str(fields.get("preferred_model") or "").lower()
    assert "composer" not in str(fields.get("effective_model") or "").lower()


def test_handoff_writes_destination_lane(monkeypatch) -> None:
    from inneros_core_runtime import ops_executor_handoff as oeh

    coll = mock.MagicMock()
    task = {
        "task_id": "ops_eefde524bfd6",
        "assignee": "cursor",
        "claim_token": "tok123",
        "execution_lane": "cursor_interactive",
        "payload": {},
    }
    coll.find_one.side_effect = [
        task,
        {**task, "assignee": "kiro", "execution_lane": "kiro_interactive"},
    ]
    db = mock.MagicMock()
    db.__getitem__.return_value = coll
    monkeypatch.setattr(oeh.mongo_store, "get_db", lambda: db)
    out = oeh.handoff_ops_task(
        "cursor", "kiro", task_id="ops_eefde524bfd6", claim_token="tok123", reason="quota"
    )
    assert out["ok"] is True
    set_doc = coll.update_one.call_args[0][1]["$set"]
    assert set_doc["execution_lane"] == "kiro_interactive"
    assert set_doc["assignee"] == "kiro"
    assert set_doc["do_not_auto_dispatch"] is True


def test_interactive_claim_overrides_freeze_for_temporal_reopen() -> None:
    assert oec.interactive_claim_overrides_freeze(
        {
            "claim_token": "tok",
            "execution_lane": "cursor_interactive",
            "do_not_auto_dispatch": True,
        }
    )
    assert not oec.interactive_claim_overrides_freeze(
        {"execution_lane": "cursor_interactive", "do_not_auto_dispatch": True}
    )
    assert not oec.interactive_claim_overrides_freeze(
        {"claim_token": "tok", "execution_lane": "cursor_headless"}
    )


def test_owner_timestamp_has_seconds() -> None:
    stamp = oec.owner_timestamp("2026-12-31T20:51:27.181917+00:00")
    assert stamp["utc"].endswith("+00:00") or "T20:51:27" in stamp["utc"]
    assert "GYT" in stamp["america_guayaquil"]
    assert ":51:27" in stamp["america_guayaquil"]
