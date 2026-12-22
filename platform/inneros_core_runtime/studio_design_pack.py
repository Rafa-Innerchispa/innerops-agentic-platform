"""Local Design Studio V5 — presets editoriales para CreatorCore (sin secretos)."""

from __future__ import annotations

import os
from typing import Any

PACK_ID = "local_design_studio_v5"

STUDIO_DESIGN_PACK_V5: dict[str, Any] = {
    "pack_id": PACK_ID,
    "version": "2026-12-21",
    "correlation_hint": "CREATORCORE-RECOVERY-20261221",
    "comfyui": {
        "checkpoint": os.getenv("STUDIO_COMFYUI_CHECKPOINT", "RealVisXL_V5.0_fp16.safetensors"),
        "default_width": 768,
        "default_height": 1024,
        "default_steps": 12,
        "negative_prompt": "text, watermark, blurry, distorted anatomy, low quality",
    },
    "storyboard": {
        "default_format": "16:9",
        "default_art_style": "tech_documentary",
        "art_styles": [
            "tech_documentary",
            "editorial_clean",
            "innerchispa_labs",
            "wired_editorial",
        ],
        "formats": ["16:9", "9:16", "1:1", "4:5"],
    },
    "documentary": {
        "default_voice": "qwen3_tts",
        "default_visual_mode": "hybrid",
        "default_style": "tech_documentary",
    },
    "gpu_profile_for_render": "image_production",
    "mcp_capabilities": [
        "studio.design_pack.v1",
        "studio.storyboard.v1",
        "studio.media_generate.v1",
        "studio.gpu_profile.v1",
        "studio.assets.v1",
    ],
}


def merge_storyboard_propose(*, title: str, brief: str, format_: str | None, art_style: str | None) -> dict[str, Any]:
    sb = STUDIO_DESIGN_PACK_V5["storyboard"]
    return {
        "title": (title or "Untitled storyboard").strip()[:200],
        "brief": (brief or "").strip()[:8000],
        "format": (format_ or sb["default_format"]).strip(),
        "art_style": (art_style or sb["default_art_style"]).strip(),
        "design_pack": PACK_ID,
    }


def merge_comfy_image_params(parameters: dict[str, Any]) -> dict[str, Any]:
    comfy = STUDIO_DESIGN_PACK_V5["comfyui"]
    return {
        "prompt": str(parameters.get("prompt") or "").strip(),
        "steps": int(parameters.get("steps") or comfy["default_steps"]),
        "width": int(parameters.get("width") or comfy["default_width"]),
        "height": int(parameters.get("height") or comfy["default_height"]),
        "checkpoint": str(parameters.get("checkpoint") or comfy["checkpoint"]),
    }