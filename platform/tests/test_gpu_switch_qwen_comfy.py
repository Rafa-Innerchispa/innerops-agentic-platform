"""gpu_switch: parar Comfy vivo + recover, sin docker real ni cambio de GPU."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

_GS_PATH = Path(__file__).resolve().parents[1] / "deploy" / "amd" / "gpu_switch.py"


def _load_gs():
    spec = importlib.util.spec_from_file_location("gpu_switch_under_test", _GS_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gs():
    return _load_gs()


def _touch_weight(root: Path, rel: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"w" * 1_000_001)


def test_stop_video_stops_live_comfy_not_missing_studio(gs, monkeypatch) -> None:
    stopped: list[str] = []
    removed: list[str] = []

    def fake_sh(cmd: list[str], timeout: int = 120) -> tuple[int, str]:
        if cmd[:2] == ["docker", "stop"]:
            stopped.append(cmd[-1])
            return 0, ""
        if cmd[:3] == ["docker", "rm", "-f"]:
            removed.append(cmd[-1])
            return 0, ""
        return 0, ""

    monkeypatch.setattr(gs, "_sh", fake_sh)
    monkeypatch.setattr(gs, "container_running", lambda n: n == "inneros-comfyui-amd")
    gs.stop_mode("video")
    assert "inneros-comfyui-amd" in stopped
    assert "inneros-video-studio" not in stopped
    assert removed == []  # no borrar el Comfy vivo


def test_video_models_accept_wan22_live_root(gs, monkeypatch) -> None:
    base = Path(__file__).resolve().parent / "_scratch_gpu_switch"
    live = base / "apps" / "models"
    catalog = base / "studio" / "models"
    created: list[Path] = []
    try:
        for rel in gs.WAN22_VIDEO_MODELS:
            path = live / rel
            _touch_weight(live, rel)
            created.append(path)
        monkeypatch.setattr(gs, "LIVE_VIDEO_MODELS_DIR", live)
        monkeypatch.setattr(gs, "VIDEO_MODELS_DIR", catalog)
        present = gs.video_models_present()
        assert present["ok"] is True
        assert present["wan22_ok"] is True
        assert present["wan21_ok"] is False
        assert present["root"] == str(live)
    finally:
        for path in created:
            if path.exists():
                path.unlink()
        for folder in sorted(base.rglob("*"), reverse=True):
            if folder.is_dir():
                folder.rmdir()
        if base.exists():
            base.rmdir()


def test_recover_interrupted_jobs_requeues(gs, monkeypatch) -> None:
    scratch = Path(__file__).resolve().parent / "_scratch_gpu_switch_cp"
    scratch.mkdir(parents=True, exist_ok=True)
    cp = scratch / "gpu-interrupted-jobs.json"
    cp.write_text(
        json.dumps([{"status": "interrupted", "prompt": {"1": {"class_type": "Wan22ImageToVideoLatent"}}}]),
        encoding="utf-8",
    )
    monkeypatch.setattr(gs, "CHECKPOINT_FILE", cp)
    monkeypatch.setattr(gs, "video_stack_up", lambda: True)

    class _Resp:
        status = 200

        def __enter__(self) -> "_Resp":
            return self

        def __exit__(self, *exc: Any) -> bool:
            return False

        def read(self) -> bytes:
            return b"{}"

    monkeypatch.setattr(gs.urllib.request, "urlopen", lambda *a, **k: _Resp())
    try:
        out = gs.recover_interrupted_jobs()
        assert out["ok"] is True
        assert out["requeued"] == 1
        saved = json.loads(cp.read_text(encoding="utf-8"))
        assert saved[0]["status"] == "requeued"
    finally:
        if cp.exists():
            cp.unlink()
        if scratch.exists():
            scratch.rmdir()


def test_recover_skips_when_video_down(gs, monkeypatch) -> None:
    scratch = Path(__file__).resolve().parent / "_scratch_gpu_switch_cp2"
    scratch.mkdir(parents=True, exist_ok=True)
    cp = scratch / "gpu-interrupted-jobs.json"
    cp.write_text(
        json.dumps([{"status": "interrupted", "prompt": {"1": {}}}]),
        encoding="utf-8",
    )
    monkeypatch.setattr(gs, "CHECKPOINT_FILE", cp)
    monkeypatch.setattr(gs, "video_stack_up", lambda: False)
    try:
        out = gs.recover_interrupted_jobs()
        assert out.get("skipped") == "video_no_activo"
        assert out["requeued"] == 0
    finally:
        if cp.exists():
            cp.unlink()
        if scratch.exists():
            scratch.rmdir()


def test_resolve_video_container_prefers_live(gs, monkeypatch) -> None:
    monkeypatch.setattr(gs, "container_running", lambda n: n == "inneros-comfyui-amd")
    assert gs.resolve_video_container() == "inneros-comfyui-amd"


def test_switch_chat_refuses_when_wan_live(gs, monkeypatch) -> None:
    class _DummyLock:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(gs, "_SwitchLock", lambda *a, **k: _DummyLock())
    monkeypatch.setattr(gs, "active_mode", lambda: "video")
    monkeypatch.setattr(gs, "read_state", lambda: {})
    monkeypatch.setattr(gs, "video_stack_up", lambda: True)
    monkeypatch.setattr(gs, "is_healthy", lambda *_a, **_k: True)
    monkeypatch.setattr(gs, "_say", lambda *_a, **_k: None)
    out = gs.switch("chat", reason="test", actor="pytest", force=False)
    assert out["ok"] is False
    assert out["error"] == "wan_live_no_switch"
