"""Router debe honrar relief-state (AMD en video) aunque vLLM responda HTTP."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from inneros_core_runtime import local_model_router as lmr

_FIX = Path(__file__).resolve().parent / "fixtures"
_COOL = {
    "SwapTotal": 8 * 1024 * 1024,
    "SwapFree": 7 * 1024 * 1024,
    "MemAvailable": 20 * 1024 * 1024,
}


def test_gpu_capacity_prefers_intel_when_amd_video(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_RELIEF_STATE", str(_FIX / "relief_state_video.json"))

    with (
        patch.object(lmr, "_http_ok", side_effect=lambda url: {"ok": True}),
        patch("inneros_core_runtime.host_memory.read_host_meminfo", return_value=_COOL),
    ):
        cap = lmr.gpu_capacity_state()

    assert cap["amd_30b_available"] is False
    assert cap["preferred_node"] == "intel"
    assert "video" in cap["reason"] or "relief" in cap["reason"]


def test_gpu_capacity_amd_when_chat_ready(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_RELIEF_STATE", str(_FIX / "relief_state_chat.json"))

    with (
        patch.object(lmr, "_http_ok", side_effect=lambda url: {"ok": True}),
        patch("inneros_core_runtime.host_memory.read_host_meminfo", return_value=_COOL),
    ):
        cap = lmr.gpu_capacity_state()

    assert cap["amd_30b_available"] is True
    assert cap["preferred_node"] == "amd"


def test_gpu_capacity_video_keeps_intel_when_relief_hot(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_RELIEF_STATE", str(_FIX / "relief_state_video.json"))
    hot = {
        "SwapTotal": 8 * 1024 * 1024,
        "SwapFree": 2 * 1024 * 1024,
        "MemAvailable": 19 * 1024 * 1024,
    }
    with (
        patch.object(lmr, "_http_ok", side_effect=lambda url: {"ok": True}),
        patch("inneros_core_runtime.host_memory.read_host_meminfo", return_value=hot),
    ):
        cap = lmr.gpu_capacity_state()

    assert cap["intel_relief_available"] is True
    assert cap["preferred_node"] == "intel"
    assert "video" in cap["reason"] or "relief" in cap["reason"]


def test_gpu_capacity_chat_stays_amd_even_if_intel_hot(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_RELIEF_STATE", str(_FIX / "relief_state_chat.json"))
    hot = {
        "SwapTotal": 8 * 1024 * 1024,
        "SwapFree": 1 * 1024 * 1024,
        "MemAvailable": 500 * 1024,
    }
    with (
        patch.object(lmr, "_http_ok", side_effect=lambda url: {"ok": True}),
        patch("inneros_core_runtime.host_memory.read_host_meminfo", return_value=hot),
    ):
        cap = lmr.gpu_capacity_state()

    assert cap["amd_30b_available"] is True
    assert cap["preferred_node"] == "amd"
    # 7B puede seguir cargado; el router igual prefiere AMD 30B en modo chat.