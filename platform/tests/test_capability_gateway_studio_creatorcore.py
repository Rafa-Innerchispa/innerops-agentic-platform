"""CreatorCore studio.* contracts: discovery, describe, invoke (mocked Studio HTTP)."""

from __future__ import annotations

from unittest.mock import patch

from inneros_core_runtime.capability_gateway import capability_describe, capability_invoke, capability_search

EXPECTED_STUDIO_CAPABILITIES = {
    "studio.status.v1",
    "studio.qwen_infer.v1",
    "studio.script_generate.v1",
    "studio.media_generate.v1",
    "studio.job_query.v1",
    "studio.web_generate.v1",
    "studio.responsive_qa.v1",
    "studio.dev_lifecycle.v1",
}

EXPECTED_CREATORCORE_CAPABILITIES = {
    "studio.storyboard.v1",
    "studio.animation_3d.v1",
    "studio.gpu_profile.v1",
    "studio.storage.v1",
    "studio.documentary.v1",
    "studio.voice_compare.v1",
    "studio.assets.v1",
    "studio.design_pack.v1",
    "studio.dev_agent.v1",
}

ALL_STUDIO = EXPECTED_STUDIO_CAPABILITIES | EXPECTED_CREATORCORE_CAPABILITIES


def test_sixteen_studio_capabilities_registered_and_describable() -> None:
    for cap_id in sorted(ALL_STUDIO):
        desc = capability_describe(cap_id)
        assert desc.get("ok") is True, f"Missing capability: {cap_id}"
        manifest = desc.get("capability") or {}
        assert manifest.get("capability_id") == cap_id
        assert manifest.get("domain") == "audiovisual_studio"


def test_capability_search_studio_finds_all_sixteen() -> None:
    found: set[str] = set()
    res = capability_search("studio", max_results=30)
    assert res.get("ok") is True
    for item in res.get("capabilities", []):
        cid = str(item.get("capability_id") or "")
        if cid.startswith("studio."):
            found.add(cid)
    assert ALL_STUDIO.issubset(found)


def test_studio_assets_invoke_mocked() -> None:
    fake = {"ok": True, "status": 200, "data": {"ok": True, "brands": ["innerchispa_labs"]}}
    with patch("inneros_core_runtime.capability_gateway_studio_creatorcore._studio_http", return_value=fake):
        res = capability_invoke("studio.assets.v1", {}, idempotency_key="cc21-assets-pytest")
    assert res.get("ok") is True
    assert res["result"]["brands"] == ["innerchispa_labs"]


def test_studio_gpu_profile_state_merges_arbiter(monkeypatch) -> None:
    studio_payload = {"ok": True, "active_profile": "ai_inference", "intel": {}, "amd": {}}
    with patch(
        "inneros_core_runtime.capability_gateway_studio_creatorcore._studio_http",
        return_value={"ok": True, "status": 200, "data": studio_payload},
    ):
        monkeypatch.setattr(
            "inneros_core_runtime.capability_gateway_studio_creatorcore.gpu_switch_status",
            lambda: {"ok": True, "source": "test", "active_mode": "chat"},
        )
        res = capability_invoke(
            "studio.gpu_profile.v1",
            {"action": "state"},
            idempotency_key="cc21-gpu-state-pytest",
        )
    assert res.get("ok") is True
    body = res["result"]
    assert body["studio_gpu_manager"]["active_profile"] == "ai_inference"
    assert body["amd_gpu_switch_arbiter"]["active_mode"] == "chat"


def test_studio_storyboard_render_requires_owner() -> None:
    res = capability_invoke(
        "studio.storyboard.v1",
        {"action": "render", "storyboard_id": "sb_test"},
        idempotency_key="cc21-sb-guard-pytest",
    )
    assert res.get("ok") is False
    assert res["result"].get("error") == "owner_approved_required_for_render"


def test_studio_dev_agent_governance_requires_owner() -> None:
    class _FakeRT:
        def approve_task(self, *args, **kwargs):  # pragma: no cover - must not be called
            raise AssertionError("approve_task called without owner approval")

    with patch(
        "inneros_core_runtime.capability_gateway_studio_creatorcore._dev_agent_runtime_instance",
        return_value=_FakeRT(),
    ):
        res = capability_invoke(
            "studio.dev_agent.v1",
            {"action": "approve", "task_id": "dev_0123456789ab"},
            idempotency_key="cc21-devagent-guard-pytest",
        )
    assert res.get("ok") is False
    assert res["result"].get("error") == "owner_approved_required_for_task_governance"


def test_studio_dev_agent_create_and_list_mocked() -> None:
    class _FakeRT:
        def create_task(self, **kwargs):
            return {"ok": True, "task": {"id": "dev_0123456789ab", "status": "queued", **kwargs}}

        def list_tasks(self, *, limit=20, status=None):
            return [{"id": "dev_0123456789ab", "status": "queued"}]

    with patch(
        "inneros_core_runtime.capability_gateway_studio_creatorcore._dev_agent_runtime_instance",
        return_value=_FakeRT(),
    ):
        created = capability_invoke(
            "studio.dev_agent.v1",
            {"action": "create", "prompt": "crea un smoke test", "repo": "Rafa-Innerchispa/inneros-local-studio"},
            idempotency_key="cc21-devagent-create-pytest",
        )
        listed = capability_invoke(
            "studio.dev_agent.v1",
            {"action": "list", "limit": 5},
            idempotency_key="cc21-devagent-list-pytest",
        )
    assert created.get("ok") is True
    assert created["result"]["task"]["status"] == "queued"
    assert listed.get("ok") is True
    assert listed["result"]["count"] == 1
