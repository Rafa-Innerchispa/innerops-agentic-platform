"""Detección honesta del turno AMD chat/video — sin cambiar el modo GPU.

Hay dos stacks de Comfy en AMD:

* vivo: contenedor ``inneros-comfyui-amd`` monta ``/home/rlopez/apps/ComfyUI``
  (Wan 2.2 TI2V 5B + nodos nativos).
* catálogo de ``gpu_switch.py``: compose ``inneros-video-studio`` monta
  ``var/video_studio/ComfyUI`` (Wan 2.1 1.3B). Ese compose **no** es el que
  está sirviendo :8188.

``gpu-mode.json`` y ``contenedores.video`` de ``gpu_switch status`` pueden
mentir: la verdad es HTTP :8000 / :8188 y ``docker ps``.

Este módulo no arranca ni para contenedores. Solo clasifica hechos y arma el
plan Qwen↔Comfy para que un switch transaccional pare el Comfy **vivo**.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping

CHAT_CONTAINER = "inneros-vllm-qwen3-coder-30b-awq"
VIDEO_CONTAINER_CANDIDATES = ("inneros-comfyui-amd", "inneros-video-studio")
GPU_SWITCH_VIDEO_CONTAINER = "inneros-video-studio"
LIVE_VIDEO_CONTAINER = "inneros-comfyui-amd"

LIVE_MODELS_ROOT = "/home/rlopez/apps/ComfyUI/models"
SWITCH_MODELS_ROOT = (
    "/home/rlopez/inneros/inneros_core/var/video_studio/ComfyUI/models"
)

WAN21_REQUIRED = (
    "diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors",
    "text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors",
    "vae/wan_2.1_vae.safetensors",
)
WAN22_REQUIRED = (
    "diffusion_models/wan2.2_ti2v_5B_fp16.safetensors",
    "text_encoders/umt5_xxl_fp16.safetensors",
    "vae/wan2.2_vae.safetensors",
)

MIN_WEIGHT_BYTES = 1_000_000


def classify_wan_filename(name: str) -> str | None:
    n = (name or "").lower()
    if any(m in n for m in ("wan2.2", "wan_2.2", "wan2_2", "wan22", "ti2v_5b")):
        return "2.2"
    if any(m in n for m in ("wan2.1", "wan_2.1", "wan2_1")):
        return "2.1"
    return None


def _rel_posix(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name


def scan_model_root(root: str | Path) -> dict[str, Any]:
    """Inventario de pesos Wan bajo un directorio de models/."""
    base = Path(root)
    found: list[str] = []
    wan21: list[str] = []
    wan22: list[str] = []
    if not base.is_dir():
        return {
            "ok": False,
            "root": str(base),
            "exists": False,
            "found": [],
            "wan_2_1": [],
            "wan_2_2": [],
            "wan21_complete": False,
            "wan22_complete": False,
        }
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size < MIN_WEIGHT_BYTES:
            continue
        rel = _rel_posix(path, base)
        found.append(rel)
        kind = classify_wan_filename(path.name)
        if kind == "2.1":
            wan21.append(rel)
        elif kind == "2.2":
            wan22.append(rel)
    names = {p.replace("\\", "/") for p in found}
    return {
        "ok": True,
        "root": str(base),
        "exists": True,
        "found": sorted(found),
        "wan_2_1": sorted(wan21),
        "wan_2_2": sorted(wan22),
        "wan21_complete": all(req in names for req in WAN21_REQUIRED),
        "wan22_complete": all(req in names for req in WAN22_REQUIRED),
    }


def live_mode_from_http(*, vllm_up: bool, comfy_up: bool) -> str:
    if vllm_up and comfy_up:
        return "conflict"
    if vllm_up:
        return "chat"
    if comfy_up:
        return "video"
    return "idle"


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or "").strip().lower()
    return text in {"1", "true", "yes", "on", "200"} or text.startswith("200")


def detect_lanes(facts: Mapping[str, Any]) -> dict[str, Any]:
    """Clasifica un snapshot (tests o recon SSH). No toca GPU."""
    running = [str(n) for n in (facts.get("containers_running") or []) if n]
    http = facts.get("http") if isinstance(facts.get("http"), Mapping) else {}
    vllm_up = _as_bool(http.get("vllm_8000") if "vllm_8000" in http else http.get("8000"))
    comfy_up = _as_bool(http.get("comfy_8188") if "comfy_8188" in http else http.get("8188"))
    live = live_mode_from_http(vllm_up=vllm_up, comfy_up=comfy_up)

    json_doc = facts.get("gpu_mode_json") if isinstance(facts.get("gpu_mode_json"), Mapping) else {}
    json_mode = str(json_doc.get("mode") or "").strip().lower() or "unknown"

    gs = facts.get("gpu_switch_status") if isinstance(facts.get("gpu_switch_status"), Mapping) else {}
    gs_containers = gs.get("contenedores") if isinstance(gs.get("contenedores"), Mapping) else {}
    gs_video_flag = bool(gs_containers.get("video"))
    gs_expected = str(
        facts.get("gpu_switch_video_container") or GPU_SWITCH_VIDEO_CONTAINER
    )

    video_running = [n for n in VIDEO_CONTAINER_CANDIDATES if n in running]
    live_video_up = LIVE_VIDEO_CONTAINER in running
    switch_studio_up = GPU_SWITCH_VIDEO_CONTAINER in running
    chat_up = CHAT_CONTAINER in running

    switch_would_stop = [gs_expected] if gs_expected else []
    missed = [n for n in video_running if n not in switch_would_stop]
    switch_safe = not missed and (not live_video_up or gs_expected == LIVE_VIDEO_CONTAINER)

    files_by_root = facts.get("files_by_root") if isinstance(facts.get("files_by_root"), Mapping) else {}
    inventories: dict[str, Any] = {}
    for label, payload in files_by_root.items():
        if isinstance(payload, Mapping) and "found" in payload:
            inventories[str(label)] = dict(payload)
            continue
        root = payload if isinstance(payload, str) else ""
        names = [str(x) for x in payload] if isinstance(payload, (list, tuple)) else []
        names_set = {n.replace("\\", "/") for n in names}
        wan21 = [n for n in names if classify_wan_filename(Path(n).name) == "2.1"]
        wan22 = [n for n in names if classify_wan_filename(Path(n).name) == "2.2"]
        inventories[str(label)] = {
            "root": root or str(label),
            "found": names,
            "wan_2_1": wan21,
            "wan_2_2": wan22,
            "wan21_complete": all(req in names_set or Path(req).name in {Path(n).name for n in names} for req in WAN21_REQUIRED),
            "wan22_complete": all(req in names_set or Path(req).name in {Path(n).name for n in names} for req in WAN22_REQUIRED),
        }

    live_inv = inventories.get("live") or {}
    catalog_inv = inventories.get("catalog") or inventories.get("switch") or {}
    wan22_live = bool(live_inv.get("wan22_complete") or live_inv.get("wan_2_2"))
    wan21_catalog = bool(catalog_inv.get("wan21_complete") or catalog_inv.get("wan_2_1"))

    blockers: list[str] = []
    if live == "conflict":
        blockers.append("vllm_and_comfy_both_up")
    if missed:
        blockers.append("gpu_switch_misses_live_comfy_container")
    if json_mode not in {"unknown", live} and live != "conflict":
        blockers.append("gpu_mode_json_drift")
    if gs_video_flag is False and live_video_up:
        blockers.append("gpu_switch_status_container_false")
    if live == "video" and not wan22_live and not wan21_catalog:
        blockers.append("no_wan_weights_on_known_roots")

    wan_nodes = [str(n) for n in (facts.get("comfy_wan_nodes") or [])]
    wan22_nodes = [n for n in wan_nodes if "22" in n or "2_2" in n or "2.2" in n.lower()]

    plan = plan_qwen_comfy_switch(
        target="chat" if live == "video" else "video",
        live_mode=live,
        video_containers_running=video_running,
        chat_running=chat_up,
        video_busy=bool(facts.get("video_busy")),
        gpu_switch_stop_names=switch_would_stop,
    )

    return {
        "ok": True,
        "readonly": True,
        "live_mode": live,
        "json_mode": json_mode,
        "json_matches_live": json_mode == live,
        "vllm_up": vllm_up,
        "comfy_up": comfy_up,
        "chat_container_running": chat_up,
        "video_containers_running": video_running,
        "live_video_container": LIVE_VIDEO_CONTAINER,
        "gpu_switch_video_container": gs_expected,
        "gpu_switch_reports_video_container": gs_video_flag,
        "container_mismatch": live_video_up and not switch_studio_up,
        "switch_would_stop": switch_would_stop,
        "switch_would_miss": missed,
        "switch_safe": bool(switch_safe) and "vllm_and_comfy_both_up" not in blockers,
        "wan": {
            "live_2_2": wan22_live,
            "catalog_2_1": wan21_catalog,
            "live_nodes_2_2": bool(wan22_nodes),
            "inventories": inventories,
        },
        "blockers": blockers,
        "qwen_comfy_switch_plan": plan,
        "no_gpu_mode_change": True,
    }


def plan_qwen_comfy_switch(
    *,
    target: str,
    live_mode: str,
    video_containers_running: Iterable[str],
    chat_running: bool,
    video_busy: bool = False,
    gpu_switch_stop_names: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Plan transaccional. Nunca ejecuta docker."""
    video_names = [str(n) for n in video_containers_running if n]
    switch_stops = [str(n) for n in (gpu_switch_stop_names or [GPU_SWITCH_VIDEO_CONTAINER]) if n]
    missed = [n for n in video_names if n not in switch_stops]

    if target == "chat":
        must_stop = list(dict.fromkeys(video_names or [LIVE_VIDEO_CONTAINER]))
        must_start = [CHAT_CONTAINER]
        refuse = []
        if video_busy:
            refuse.append("trabajo_video_activo")
        if missed:
            refuse.append("gpu_switch_would_leave_live_comfy")
        return {
            "ok": not refuse,
            "target": "chat",
            "from": live_mode,
            "must_stop": must_stop,
            "must_start": must_start,
            "legacy_gpu_switch_stops": switch_stops,
            "legacy_misses": missed,
            "refuse_reasons": refuse,
            "rollback": {"restart": must_stop, "if_chat_fails": True},
            "execute": False,
        }

    if target == "video":
        must_stop = [CHAT_CONTAINER] if chat_running or live_mode == "chat" else [CHAT_CONTAINER]
        must_start = [LIVE_VIDEO_CONTAINER]
        refuse = []
        if live_mode == "conflict":
            refuse.append("vllm_and_comfy_both_up")
        return {
            "ok": not refuse,
            "target": "video",
            "from": live_mode,
            "must_stop": must_stop,
            "must_start": must_start,
            "do_not_start": [GPU_SWITCH_VIDEO_CONTAINER],
            "note": "No levantar inneros-video-studio: pelearía :8188 con el Comfy vivo.",
            "legacy_gpu_switch_stops": switch_stops,
            "refuse_reasons": refuse,
            "rollback": {"restart": [CHAT_CONTAINER], "if_video_fails": True},
            "execute": False,
        }

    return {"ok": False, "error": f"modo_desconocido:{target}", "execute": False}


def recover_plan(checkpoints: list[Mapping[str, Any]], *, video_up: bool) -> dict[str, Any]:
    """Qué haría recover_interrupted_jobs, sin POST a Comfy."""
    pending = [c for c in checkpoints if c.get("status") == "interrupted" and c.get("prompt")]
    if not video_up:
        return {
            "ok": True,
            "requeued": 0,
            "skipped": "video_no_activo",
            "pending": len(pending),
            "execute": False,
        }
    return {
        "ok": True,
        "would_requeue": len(pending),
        "lost": sum(1 for c in checkpoints if c.get("status") == "interrupted" and not c.get("prompt")),
        "execute": False,
    }
