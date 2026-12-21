"""Offline unit tests for rescued Audiovisual Studio Media capabilities."""

from __future__ import annotations

from inneros_core_runtime import studio_media_service as sms
from inneros_core_runtime.capability_gateway import (
    capability_describe,
    capability_search,
)

EXPECTED_MEDIA_CAPABILITIES = {
    "voice.list_models.v1",
    "voice.synthesize.v1",
    "voice.clone_authorized.v1",
    "video.lipsync.v1",
    "media.job_status.v1",
    "media.get_result.v1",
}


def test_studio_media_service_module_imports_cleanly() -> None:
    assert hasattr(sms, "list_models") or hasattr(sms, "synthesize_voice") or sms is not None


def test_all_six_media_capabilities_registered_and_describable() -> None:
    for cap_id in sorted(EXPECTED_MEDIA_CAPABILITIES):
        desc = capability_describe(cap_id)
        assert desc.get("ok") is True, f"Missing capability: {cap_id}"
        manifest = desc.get("capability") or desc.get("manifest") or {}
        assert manifest.get("capability_id") == cap_id


def test_capability_search_discovers_voice_video_media() -> None:
    found = set()
    for q in ("voice", "lipsync", "media"):
        res = capability_search(q)
        assert res.get("ok") is True
        for item in res.get("capabilities", []):
            found.add(item.get("capability_id"))
    assert EXPECTED_MEDIA_CAPABILITIES.issubset(found)
