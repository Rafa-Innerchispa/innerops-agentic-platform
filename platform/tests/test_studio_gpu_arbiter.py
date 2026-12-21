"""Unit tests for CreatorCore gpu_switch arbiter helpers."""

from __future__ import annotations

from inneros_core_runtime import studio_gpu_arbiter as sga


def test_profile_to_switch_mode_mapping() -> None:
    assert sga._profile_to_switch_mode("video_production") == "video"
    assert sga._profile_to_switch_mode("ai_inference") == "chat"
    assert sga._profile_to_switch_mode("image_production") is None


def test_request_amd_mode_switch_skips_without_owner() -> None:
    res = sga.request_amd_mode_switch("video_production", owner_approved=False)
    assert res.get("skipped") is True