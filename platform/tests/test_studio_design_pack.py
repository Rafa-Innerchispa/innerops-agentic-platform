"""Studio V5 design pack helpers and capability guards."""

from __future__ import annotations

from unittest.mock import patch

from inneros_core_runtime import studio_design_pack as sdp
from inneros_core_runtime.capability_gateway import capability_describe, capability_invoke


def test_merge_storyboard_propose_defaults() -> None:
    body = sdp.merge_storyboard_propose(title="Demo", brief="InnerOS intro", format_=None, art_style=None)
    assert body["design_pack"] == sdp.PACK_ID
    assert body["format"] == "16:9"
    assert body["art_style"] == "tech_documentary"


def test_design_pack_get_pack_describe() -> None:
    desc = capability_describe("studio.design_pack.v1")
    assert desc.get("ok") is True


def test_design_pack_queue_requires_owner() -> None:
    res = capability_invoke(
        "studio.design_pack.v1",
        {"action": "queue_hero_image", "prompt": "labs hero"},
        idempotency_key="v5-hero-owner-gate",
    )
    assert res.get("ok") is False
    assert "owner_approved" in str(res.get("error", ""))


def test_design_pack_get_pack_invoke() -> None:
    res = capability_invoke("studio.design_pack.v1", {"action": "get_pack"}, idempotency_key="v5-pack-read")
    assert res.get("ok") is True
    assert res["result"]["pack"]["pack_id"] == sdp.PACK_ID


def test_design_pack_propose_storyboard_mocked() -> None:
    fake = {"ok": True, "status": 200, "data": {"storyboard_id": "sb_v5"}}
    with patch(
        "inneros_core_runtime.capability_gateway_studio_creatorcore._studio_http",
        return_value=fake,
    ):
        res = capability_invoke(
            "studio.design_pack.v1",
            {"action": "propose_storyboard", "title": "T", "brief": "B"},
            idempotency_key="v5-propose",
        )
    assert res.get("ok") is True
    assert res["result"].get("design_pack") == sdp.PACK_ID