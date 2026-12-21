"""Route audiovisual / InnerOS Studio OPS to render preflight — not platform pytest."""
from __future__ import annotations

import json
import os
from typing import Any

from inneros_core_runtime import ops_execution_class as oec

STUDIO_REPO_MARKERS = ("inneros-local-studio",)

INNERSPARK_MARKERS = (
    "innerspark",
    "render_episode",
    "audiovisual_studio",
    "inner spark",
)

DELIVERABLE_TYPES = frozenset({"mp4", "video", "studio_render", "episode_render"})

STUDIO_RENDER_PREFLIGHT = ("python3", "-m", "py_compile", "scripts/render_episode.py")
STUDIO_RENDER_PROFILE = "studio-render-preflight"

VOICE_ASSET_ID_DEFAULT = "voice_c957f3d43e01"


def _task_blob(task: dict[str, Any]) -> str:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    parts = [
        str(task.get("title") or ""),
        str(task.get("objective") or ""),
        str(task.get("correlation_id") or ""),
        str(payload.get("intent") or ""),
    ]
    if payload:
        try:
            parts.append(json.dumps(payload)[:4000])
        except TypeError:
            pass
    return " ".join(parts).lower()


def is_studio_product_repo(repo: str) -> bool:
    name = (repo or "").strip().lower()
    return any(marker in name for marker in STUDIO_REPO_MARKERS)


def is_studio_render_task(task: dict[str, Any]) -> bool:
    """True when bounded verify should target Studio render tooling, not generic pytest."""
    from inneros_core_runtime import ops_dispatch_policy as odp

    if odp.is_studio_product_coding_task(task) or odp.is_host_service_deploy_task(task):
        return False
    repo = str(task.get("repo") or "")
    if not is_studio_product_repo(repo):
        return False
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    deliverable = str(payload.get("deliverable_type") or "").strip().lower()
    if deliverable in DELIVERABLE_TYPES:
        return True
    if payload.get("studio_render") is True:
        return True
    if oec.is_delivery_media_task(task):
        return True
    text = _task_blob(task)
    if any(m in text for m in INNERSPARK_MARKERS):
        return True
    if str(task.get("task_class") or "").strip().lower() in {"media", "video", "studio"}:
        return True
    return False


def studio_render_preflight_command() -> list[str]:
    return list(STUDIO_RENDER_PREFLIGHT)


def studio_render_profile() -> str:
    return STUDIO_RENDER_PROFILE


def render_engine_blocker(task: dict[str, Any]) -> dict[str, Any] | None:
    """Explicit blocked receipt when ComfyUI / Wan engine is required but not certified ready."""
    if not is_studio_render_task(task):
        return None
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    text = _task_blob(task)
    needs_wan = payload.get("require_comfy_wan") is True or payload.get("video_engine") == "comfy_wan"
    # Do not block slide/ffmpeg renders when the objective merely mentions Comfy as fallback.
    needs_wan = needs_wan or any(m in text for m in ("wan 2.2", "wan2.2", "wan2_2", "ti2v_5b"))
    if not needs_wan:
        return None
    if os.getenv("INNEROS_COMFY_WAN_READY", "").strip().lower() in {"1", "true", "yes", "on"}:
        return None
    if payload.get("skip_engine_gate") is True:
        return None
    voice = str(payload.get("voice_asset_id") or VOICE_ASSET_ID_DEFAULT)
    return {
        "ok": False,
        "blocker": "studio_engine_not_ready",
        "owner_outcome_class": "blocked_owner_action",
        "owner_next_action": (
            "Completar aprovisionamiento ComfyUI Wan 2.2 5B en AMD (3 componentes pendientes). "
            f"Audio XTTS conservar voice_id={voice}; render episode vía scripts/render_episode.py cuando motor listo."
        ),
        "reason": "comfy_wan_not_certified",
        "bounded_executor": True,
        "verify_routing": "studio_render_blocked_preflight",
    }