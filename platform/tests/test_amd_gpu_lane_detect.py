"""Carril B: detección Wan/contenedor y plan Qwen↔Comfy sin tocar GPU."""
from __future__ import annotations

from pathlib import Path

from inneros_core_runtime import amd_gpu_lane_detect as det


def _live_facts(**extra):
    facts = {
        "containers_running": ["inneros-comfyui-amd"],
        "http": {"vllm_8000": False, "comfy_8188": 200},
        "gpu_mode_json": {"mode": "video", "source": "gpu_switch_live"},
        "gpu_switch_status": {"contenedores": {"video": False, "chat": False}, "modo_activo": "video"},
        "gpu_switch_video_container": "inneros-video-studio",
        "files_by_root": {
            "live": [
                "diffusion_models/wan2.2_ti2v_5B_fp16.safetensors",
                "text_encoders/umt5_xxl_fp16.safetensors",
                "vae/wan2.2_vae.safetensors",
            ],
            "catalog": [
                "diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors",
                "text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                "vae/wan_2.1_vae.safetensors",
            ],
        },
        "comfy_wan_nodes": ["Wan22ImageToVideoLatent", "Wan22FunControlToVideo"],
        "video_busy": False,
    }
    facts.update(extra)
    return facts


def test_classify_wan_filenames() -> None:
    assert det.classify_wan_filename("wan2.2_ti2v_5B_fp16.safetensors") == "2.2"
    assert det.classify_wan_filename("wan2.1_t2v_1.3B_fp16.safetensors") == "2.1"
    assert det.classify_wan_filename("umt5_xxl_fp16.safetensors") is None


def test_live_video_has_wan22_catalog_has_wan21() -> None:
    report = det.detect_lanes(_live_facts())
    assert report["live_mode"] == "video"
    assert report["json_matches_live"] is True
    assert report["container_mismatch"] is True
    assert report["switch_would_miss"] == ["inneros-comfyui-amd"]
    assert report["switch_safe"] is False
    assert "gpu_switch_misses_live_comfy_container" in report["blockers"]
    assert report["wan"]["live_2_2"] is True
    assert report["wan"]["catalog_2_1"] is True
    assert report["wan"]["live_nodes_2_2"] is True
    assert report["no_gpu_mode_change"] is True


def test_switch_plan_refuses_legacy_stop_that_leaves_comfy() -> None:
    report = det.detect_lanes(_live_facts())
    plan = report["qwen_comfy_switch_plan"]
    assert plan["execute"] is False
    assert plan["target"] == "chat"
    assert "inneros-comfyui-amd" in plan["must_stop"]
    assert "gpu_switch_would_leave_live_comfy" in plan["refuse_reasons"]
    assert plan["ok"] is False


def test_switch_plan_ok_when_gpu_switch_stops_live_container() -> None:
    facts = _live_facts()
    facts["gpu_switch_video_container"] = "inneros-comfyui-amd"
    facts["gpu_switch_status"] = {"contenedores": {"video": True}, "modo_activo": "video"}
    report = det.detect_lanes(facts)
    assert report["switch_would_miss"] == []
    plan = det.plan_qwen_comfy_switch(
        target="chat",
        live_mode="video",
        video_containers_running=["inneros-comfyui-amd"],
        chat_running=False,
        video_busy=False,
        gpu_switch_stop_names=["inneros-comfyui-amd"],
    )
    assert plan["ok"] is True
    assert plan["must_start"] == [det.CHAT_CONTAINER]
    assert plan["execute"] is False


def test_busy_video_blocks_chat_switch() -> None:
    plan = det.plan_qwen_comfy_switch(
        target="chat",
        live_mode="video",
        video_containers_running=["inneros-comfyui-amd"],
        chat_running=False,
        video_busy=True,
        gpu_switch_stop_names=["inneros-comfyui-amd"],
    )
    assert plan["ok"] is False
    assert "trabajo_video_activo" in plan["refuse_reasons"]


def test_video_target_must_not_start_duplicate_studio() -> None:
    plan = det.plan_qwen_comfy_switch(
        target="video",
        live_mode="chat",
        video_containers_running=[],
        chat_running=True,
        gpu_switch_stop_names=["inneros-video-studio"],
    )
    assert plan["must_start"] == [det.LIVE_VIDEO_CONTAINER]
    assert det.GPU_SWITCH_VIDEO_CONTAINER in plan["do_not_start"]


def test_conflict_when_both_http_up() -> None:
    report = det.detect_lanes(
        _live_facts(
            containers_running=["inneros-comfyui-amd", "inneros-vllm-qwen3-coder-30b-awq"],
            http={"vllm_8000": 200, "comfy_8188": 200},
        )
    )
    assert report["live_mode"] == "conflict"
    assert "vllm_and_comfy_both_up" in report["blockers"]


def test_json_drift() -> None:
    report = det.detect_lanes(_live_facts(gpu_mode_json={"mode": "chat"}))
    assert report["json_matches_live"] is False
    assert "gpu_mode_json_drift" in report["blockers"]


def test_scan_model_root_tmp() -> None:
    models = Path(__file__).resolve().parent / "_scratch_wan_models"
    target = models / "diffusion_models" / "wan2.2_ti2v_5B_fp16.safetensors"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * 1_000_001)
        inv = det.scan_model_root(models)
        assert inv["wan_2_2"]
        assert inv["wan22_complete"] is False  # faltan vae + umt5
    finally:
        if target.exists():
            target.unlink()
        if target.parent.exists():
            target.parent.rmdir()
        if models.exists():
            models.rmdir()


def test_recover_plan_skips_without_video() -> None:
    out = det.recover_plan([{"status": "interrupted", "prompt": {"1": {}}}], video_up=False)
    assert out["skipped"] == "video_no_activo"
    assert out["execute"] is False


def test_recover_plan_counts_pending_when_video_up() -> None:
    out = det.recover_plan(
        [
            {"status": "interrupted", "prompt": {"1": {}}},
            {"status": "interrupted"},
            {"status": "requeued", "prompt": {"2": {}}},
        ],
        video_up=True,
    )
    assert out["would_requeue"] == 1
    assert out["lost"] == 1
    assert out["execute"] is False
