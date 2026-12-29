"""Router debe honrar relief-state (AMD en video) aunque vLLM responda HTTP."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from inneros_core_runtime import local_model_router as lmr

_FIX = Path(__file__).resolve().parent / "fixtures"
_COOL = {
    "SwapTotal": 8 * 1024 * 1024,
    "SwapFree": 7 * 1024 * 1024,
    "MemAvailable": 20 * 1024 * 1024,
}
_HOT = {
    "SwapTotal": 8 * 1024 * 1024,
    "SwapFree": 1 * 1024 * 1024,
    "MemAvailable": 500 * 1024,
}


@pytest.fixture(autouse=True)
def _fresh_relief_file(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_RELIEF_STATE_STALE_SECONDS", "99999999")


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
    assert cap["preferred_node"] not in {"cloud", "openai"}


def test_gpu_capacity_video_cold_intel_pressure_backpressures(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_RELIEF_STATE", str(_FIX / "relief_state_video_cold.json"))
    with (
        patch.object(lmr, "_http_ok", side_effect=lambda url: {"ok": True}),
        patch("inneros_core_runtime.host_memory.read_host_meminfo", return_value=_HOT),
    ):
        cap = lmr.gpu_capacity_state()

    assert cap["amd_30b_available"] is False
    assert cap["intel_relief_available"] is False
    assert cap["preferred_node"] is None
    assert "backpressure" in cap["reason"]
    assert cap["preferred_node"] not in {"cloud", "openai"}


def test_video_mode_preempts_to_intel_without_vllm_failover(monkeypatch) -> None:
    capacity = {
        "preferred_node": "intel",
        "intel_relief_available": True,
        "intel_relief_model": "qwen2.5:7b",
        "amd_mode": "video",
        "reason": "amd_video_reserved_using_intel_relief",
    }

    def fake_ok(url: str) -> dict:
        return {"ok": "/api/tags" in url}

    with (
        patch.object(
            lmr,
            "classify_task_runtime",
            return_value={
                "task_type": "coding",
                "recommended_provider": "local-amd-5",
                "recommended_backend": "vllm",
                "recommended_model": "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
                "reason": "test",
                "capacity": capacity,
            },
        ),
        patch.object(lmr, "gpu_capacity_state", return_value=capacity),
        patch.object(lmr, "local_model_health", return_value={"ok": True}),
        patch.object(lmr, "_http_ok", side_effect=fake_ok),
        patch.object(lmr, "_intel_ollama_fallback") as fallback,
        patch.object(lmr, "_pick_installed_ollama_model", return_value="qwen2.5:7b"),
        patch.object(
            lmr,
            "_http_json",
            return_value={"ok": True, "data": {"message": {"content": "relief"}}},
        ),
        patch.object(lmr, "_log_route", return_value={"ok": True}),
    ):
        out = lmr.run_local_model(task_type="coding", prompt="ping")

    fallback.assert_not_called()
    assert out.get("ok") is True
    assert out.get("selected_node") == "intel"
    assert out.get("response") == "relief"


def test_gpu_capacity_stale_video_file_defers_to_live_vllm(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_RELIEF_STATE", str(_FIX / "relief_state_video.json"))
    monkeypatch.setenv("INNEROS_RELIEF_STATE_STALE_SECONDS", "1")
    stale_mtime = 1_000_000.0
    with (
        patch.object(lmr, "_http_ok", side_effect=lambda url: {"ok": True}),
        patch("inneros_core_runtime.host_memory.read_host_meminfo", return_value=_COOL),
        patch("os.path.getmtime", return_value=stale_mtime),
    ):
        cap = lmr.gpu_capacity_state()

    assert cap["relief_state_stale"] is True
    assert cap["amd_30b_available"] is True
    assert cap["preferred_node"] == "amd"
    assert cap.get("stale_override") == "vllm_up"