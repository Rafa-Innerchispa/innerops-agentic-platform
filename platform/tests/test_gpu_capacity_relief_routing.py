"""Router debe honrar relief-state (AMD en video) aunque vLLM responda HTTP."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from inneros_core_runtime import local_model_router as lmr

_FIX = Path(__file__).resolve().parent / "fixtures"


def test_gpu_capacity_prefers_intel_when_amd_video(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_RELIEF_STATE", str(_FIX / "relief_state_video.json"))

    with patch.object(lmr, "_http_ok", side_effect=lambda url: {"ok": True}):
        cap = lmr.gpu_capacity_state()

    assert cap["amd_30b_available"] is False
    assert cap["preferred_node"] == "intel"
    assert "video" in cap["reason"] or "relief" in cap["reason"]


def test_gpu_capacity_amd_when_chat_ready(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_RELIEF_STATE", str(_FIX / "relief_state_chat.json"))

    with patch.object(lmr, "_http_ok", side_effect=lambda url: {"ok": True}):
        cap = lmr.gpu_capacity_state()

    assert cap["amd_30b_available"] is True
    assert cap["preferred_node"] == "amd"