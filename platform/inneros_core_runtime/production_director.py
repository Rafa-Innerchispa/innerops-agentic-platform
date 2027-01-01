"""CreatorCore Production Director V1 — durable audiovisual orchestration.

Reuses the existing Studio APIs (narration, Wan/edit jobs), Universal Artifact
Delivery and the GPU lease router.  No parallel renderer/storage is created.
"""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import subprocess
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

STUDIO_URL = os.getenv("INNEROS_STUDIO_LOCAL_URL", "http://127.0.0.1:8767").rstrip("/")
STUDIO_ENV = Path(os.getenv("INNEROS_STUDIO_ENV_FILE", "/home/rlopez/inneros/inneros_core/var/inneros-local-studio/studio_private.env"))
DB_PATH = Path(os.getenv("INNEROS_PRODUCTION_DB", "/home/rlopez/data/ralfia/creatorcore_storage/productions/productions.sqlite3"))
ARTIFACT_ROOT = Path("/home/rlopez/inneros/inneros_core/var/evidence")
POLL_SEC = float(os.getenv("INNEROS_PRODUCTION_POLL_SEC", "3"))
JOB_TIMEOUT = int(os.getenv("INNEROS_PRODUCTION_JOB_TIMEOUT_SEC", "7200"))
# Warm GPU lease batching for the VISUALS stage.  Wan 2.2 clips are rendered
# back-to-back on the same R9700; stopping ComfyUI and reloading Qwen after
# every 5 s clip cost minutes of model swapping per clip (and each vLLM
# restart could OOM-loop).  The Director keeps one exclusive lease warm for a
# bounded batch of clips and restores Qwen once per batch.
ROUTER_URL = os.getenv("INNEROS_GPU_ROUTER_URL", "http://127.0.0.1:8799").rstrip("/")
LEASE_BATCH_CLIPS = max(1, int(os.getenv("INNEROS_PRODUCTION_LEASE_BATCH_CLIPS", "8")))
LEASE_BATCH_MAX_SEC = float(os.getenv("INNEROS_PRODUCTION_LEASE_BATCH_MAX_SEC", "5400"))
LEASE_BATCH_TTL_SEC = int(os.getenv("INNEROS_PRODUCTION_LEASE_BATCH_TTL_SEC", "900"))

STAGES = ["VALIDATING", "PLANNING", "NARRATION", "VISUALS", "ASSEMBLY", "QUALITY_CHECK", "EXPORT", "PRIVATE_REVIEW"]
ACTIVE_STATUSES = {"queued", "validating", "planning", "narration", "visuals", "assembly", "quality_check", "export"}

VISUAL_PROFILES = {
    "express": {"label": "Express", "engine": "local_stills", "uses_wan": False, "uses_amd": False, "default_resolution": {"width": 1920, "height": 1080}},
    "balanced_cinematic": {"label": "Balanced Cinematic", "engine": "local_stills", "uses_wan": False, "uses_amd": False, "default_resolution": {"width": 1920, "height": 1080}},
    "cinematic": {"label": "Cinematic", "engine": "hybrid", "uses_wan": True, "uses_amd": True, "default_resolution": {"width": 1280, "height": 704}},
    "maximum": {"label": "Maximum", "engine": "wan22", "uses_wan": True, "uses_amd": True, "default_resolution": {"width": 1280, "height": 704}},
}
LOCAL_VISUAL_PROFILES = {"express", "balanced_cinematic"}
_VISUAL_PROFILE_ALIASES = {
    "express": "express",
    "balanced": "balanced_cinematic",
    "balanced_cinematic": "balanced_cinematic",
    "balanced cinematic": "balanced_cinematic",
    "balanced-cinematic": "balanced_cinematic",
    "cinematic": "cinematic",
    "maximum": "maximum",
    "maximo": "maximum",
    "máximo": "maximum",
}


def normalise_visual_profile(value: Any, default: str = "cinematic") -> str:
    key = str(value or default).strip().lower()
    return _VISUAL_PROFILE_ALIASES.get(key, key)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _studio_token() -> str:
    tok = os.getenv("STUDIO_PRIVATE_TOKEN", "").strip()
    if tok:
        return tok
    if STUDIO_ENV.is_file():
        for line in STUDIO_ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("STUDIO_PRIVATE_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _studio(method: str, path: str, body: dict[str, Any] | None = None, *, timeout: float = 30.0) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {_studio_token()}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        with httpx.Client(base_url=STUDIO_URL, timeout=timeout, trust_env=False) as c:
            r = c.request(method, path, headers=headers, json=body)
            try:
                data = r.json()
            except Exception:
                data = {"raw": r.text[:1000]}
            if r.status_code >= 400:
                return {"ok": False, "status": r.status_code, "error": data.get("detail") if isinstance(data, dict) else str(data)[:400]}
            return data if isinstance(data, dict) else {"ok": True, "data": data}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _router(method: str, path: str, body: dict[str, Any] | None = None, *, read_timeout: float = 60.0) -> tuple[int | None, dict[str, Any]]:
    """Call the loopback GPU lease router (never exposes its token in logs)."""
    try:
        with httpx.Client(base_url=ROUTER_URL, timeout=httpx.Timeout(30.0, read=read_timeout), trust_env=False) as c:
            r = c.request(method, path, json=body)
            try:
                data = r.json()
            except Exception:
                data = {"raw": r.text[:600]}
            return r.status_code, data if isinstance(data, dict) else {"data": data}
    except Exception as exc:
        return None, {"error": f"{type(exc).__name__}: {exc}"[:300]}


def _lease_acquire(holder: str, *, wait_sec: float = 900.0) -> dict[str, Any]:
    """Acquire (or idempotently re-attach to) the exclusive video lease."""
    deadline = time.time() + wait_sec
    last = ""
    while True:
        code, data = _router("POST", "/lease/acquire", {"job_id": holder, "ttl_sec": LEASE_BATCH_TTL_SEC, "reuse": True}, read_timeout=300.0)
        if code == 200 and data.get("lease_token"):
            return data
        if code == 409:
            retry = max(3, min(30, int(data.get("retry_after_sec") or 15)))
            last = f"gpu_busy:{data.get('holder')}"
            if time.time() + retry > deadline:
                raise RuntimeError(f"gpu_lease_busy:{data.get('holder')}")
            time.sleep(retry)
            continue
        if code is None:
            # Client read timeout: the router may still have completed the
            # acquire.  Retrying with reuse=true returns the same lease.
            last = str(data)[:200]
            if time.time() > deadline:
                raise RuntimeError(f"gpu_lease_timeout:{last}")
            time.sleep(5)
            continue
        raise RuntimeError(f"gpu_lease_error:{code}:{str(data)[:200]}")


def _lease_renew(token: str) -> bool:
    code, _ = _router("POST", "/lease/renew", {"lease_token": token, "extend_sec": 300}, read_timeout=20.0)
    return code == 200


def _lease_release(token: str, reason: str) -> tuple[int | None, dict[str, Any]]:
    return _router("POST", "/lease/release", {"lease_token": token, "reason": reason}, read_timeout=700.0)


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=10000;")
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS productions (
                id TEXT PRIMARY KEY,
                project_id TEXT,
                title TEXT NOT NULL,
                scope TEXT NOT NULL DEFAULT 'demo_25s',
                status TEXT NOT NULL DEFAULT 'created',
                stage TEXT NOT NULL DEFAULT 'VALIDATING',
                progress REAL NOT NULL DEFAULT 0,
                config_json TEXT NOT NULL DEFAULT '{}',
                state_json TEXT NOT NULL DEFAULT '{}',
                result_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS production_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                production_id TEXT NOT NULL,
                at TEXT NOT NULL,
                stage TEXT,
                event TEXT NOT NULL,
                data_json TEXT NOT NULL DEFAULT '{}'
            );
            """
        )


def _event(pid: str, event: str, *, stage: str = "", data: dict[str, Any] | None = None) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO production_events(production_id, at, stage, event, data_json) VALUES(?,?,?,?,?)",
            (pid, _now(), stage, event, json.dumps(data or {}, ensure_ascii=False)[:20000]),
        )


def _decode(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    for k in ("config", "state", "result"):
        d[k] = json.loads(d.pop(k + "_json", "null") or "null")
    return d


def _get(pid: str) -> dict[str, Any] | None:
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM productions WHERE id=?", (pid,)).fetchone()
    return _decode(row) if row else None


def _update(pid: str, **fields: Any) -> None:
    for k in ("config", "state", "result"):
        if k in fields:
            fields[k + "_json"] = json.dumps(fields.pop(k), ensure_ascii=False)[:500000]
    fields["updated_at"] = _now()
    cols = ", ".join(f"{k}=?" for k in fields)
    with _connect() as conn:
        conn.execute(f"UPDATE productions SET {cols} WHERE id=?", list(fields.values()) + [pid])


def _load_project(project_id: str) -> dict[str, Any] | None:
    res = _studio("GET", "/api/documentaries", timeout=15)
    for p in res.get("projects") or []:
        if p.get("id") == project_id:
            return p
    return None


def _storyboard_of(ch: dict[str, Any]) -> dict[str, Any]:
    raw = ch.get("storyboard")
    if isinstance(raw, dict):
        return raw
    blob = ch.get("storyboard_json")
    if isinstance(blob, str) and blob.strip():
        try:
            val = json.loads(blob)
            if isinstance(val, dict):
                return val
        except Exception:
            pass
    return {}


def _normalise_chapters(project: dict[str, Any], *, total_seconds: float | None = None) -> list[dict[str, Any]]:
    """Seconds are canonical; distribute/scaled proportionally to total_seconds.

    Legacy target_minutes is only read for compatibility. No per-chapter minimum
    of 60 seconds is imposed.
    """
    defaults = [25, 40, 40, 40, 40, 40, 40, 45, 40, 10]
    raw_chapters = list(project.get("chapters") or [])
    explicit: list[float | None] = []
    for ch in raw_chapters:
        sec = ch.get("target_seconds")
        if sec is None or float(sec or 0) <= 0:
            tm = float(ch.get("target_minutes") or 0)
            sec = tm * 60.0 if tm > 0 else None
        explicit.append(float(sec) if sec is not None and float(sec) > 0 else None)
    if total_seconds is not None and total_seconds > 0 and raw_chapters:
        total = float(total_seconds)
        known_sum = sum(float(x) for x in explicit if x)
        missing = sum(1 for x in explicit if not x)
        if known_sum > 0:
            if missing:
                missing_each = max(0.1, (total - known_sum) / missing) if total > known_sum else total / len(explicit)
                weights = [float(x) if x else missing_each for x in explicit]
            else:
                weights = [float(x) for x in explicit if x]
            wsum = sum(weights) or 1.0
            targets = [total * w / wsum for w in weights]
        else:
            targets = [total / len(explicit)] * len(explicit)
    else:
        targets = [float(x) if x else float(defaults[idx] if idx < len(defaults) else 30) for idx, x in enumerate(explicit)]
    out = []
    for idx, (ch, sec) in enumerate(zip(raw_chapters, targets)):
        sb = _storyboard_of(ch)
        keyframes = ch.get("keyframes") if isinstance(ch.get("keyframes"), list) else (sb.get("keyframes") or sb.get("shots") or [])
        out.append({
            **ch,
            "target_seconds": round(float(sec), 3),
            "target_minutes": round(float(sec) / 60.0, 6),
            "narration": str(ch.get("narration") or ""),
            "visual_prompt": str(ch.get("visual_prompt") or ""),
            "keyframes": keyframes if isinstance(keyframes, list) else [],
        })
    return out


def create_production(payload: dict[str, Any]) -> dict[str, Any]:
    init_db()
    project_id = str(payload.get("project_id") or "").strip()
    project = _load_project(project_id) if project_id else None
    if project_id and not project:
        return {"ok": False, "error": "project_not_found", "project_id": project_id}
    if not project:
        manifest = payload.get("manifest") if isinstance(payload.get("manifest"), dict) else {}
        if not manifest:
            return {"ok": False, "error": "project_id_or_manifest_required"}
        project = {"id": manifest.get("project_id") or "manifest", "title": manifest.get("title") or "Producción", "chapters": manifest.get("chapters") or []}
    scope = str(payload.get("scope") or "demo_25s").strip().lower()
    raw_profile = payload.get("visual_profile") or payload.get("profile") or payload.get("audiovisual_profile") or "cinematic"
    visual_profile = normalise_visual_profile(raw_profile)
    if visual_profile not in VISUAL_PROFILES:
        return {"ok": False, "error": "invalid_visual_profile", "allowed": list(VISUAL_PROFILES), "received": str(raw_profile), "recovery": "Usa visual_profile: express|balanced_cinematic|cinematic|maximum"}
    raw_target = payload.get("target_seconds")
    if raw_target is None and not scope.startswith("demo"):
        raw_target = project.get("target_seconds")
    if raw_target is None:
        raw_target = 25 if scope.startswith("demo") else sum(float(c.get("target_seconds") or (float(c.get("target_minutes") or 0) * 60) or 30) for c in (project.get("chapters") or []))
    target_seconds = float(raw_target)
    if target_seconds <= 0:
        return {"ok": False, "error": "invalid_target_seconds", "target_seconds": target_seconds, "recovery": "target_seconds debe ser > 0"}
    chapters = _normalise_chapters(project, total_seconds=target_seconds if not scope.startswith("demo") else None)
    if not chapters:
        return {"ok": False, "error": "project_without_chapters"}
    if scope.startswith("demo") and not payload.get("target_seconds"):
        target_seconds = 25.0
    pid = "prod_" + uuid.uuid4().hex[:12]
    language = str(payload.get("language") or project.get("language") or "es").strip().lower()
    default_voice = "kokoro:am_michael" if language == "en" else "kokoro:em_alex"
    voice_id = str(payload.get("voice_id") or default_voice)
    default_speed = 0.94 if visual_profile in LOCAL_VISUAL_PROFILES else 1.05
    profile_meta = VISUAL_PROFILES[visual_profile]
    resolution = payload.get("resolution") if isinstance(payload.get("resolution"), dict) else profile_meta["default_resolution"]
    transition = str(payload.get("transition") or "fade").strip().lower()
    transition_sec = float(payload.get("transition_sec") if payload.get("transition_sec") is not None else 0.45)
    config = {
        "project_id": project_id or project.get("id"),
        "title": payload.get("title") or project.get("title") or "Producción InnerOS",
        "subtitle": payload.get("subtitle") or project.get("subtitle") or "",
        "brand": payload.get("brand") or project.get("brand") or "innerspark",
        "scope": scope,
        "target_seconds": target_seconds,
        "visual_profile": visual_profile,
        "visual_engine": profile_meta["engine"],
        "language": language,
        "voice_id": voice_id,
        "voice_speed": float(payload.get("voice_speed") if payload.get("voice_speed") is not None else default_speed),
        "pause_ms": int(payload.get("pause_ms") if payload.get("pause_ms") is not None else 180),
        "paragraph_pause_ms": int(payload.get("paragraph_pause_ms") if payload.get("paragraph_pause_ms") is not None else 800),
        "lead_in_ms": int(payload.get("lead_in_ms") or 0),
        "tail_ms": int(payload.get("tail_ms") or 0),
        "aspect": payload.get("aspect") or "16:9",
        "resolution": {"width": int(resolution.get("width") or profile_meta["default_resolution"]["width"]), "height": int(resolution.get("height") or profile_meta["default_resolution"]["height"])},
        "fps": int(payload.get("fps") or 24),
        "transition": transition,
        "transition_sec": transition_sec,
        "image_quality": payload.get("image_quality") or "cinematic",
        "local_motion": payload.get("local_motion") or "auto",
        "fit_to_narration": bool(payload.get("fit_to_narration", True)),
        "tail_padding_sec": float(payload.get("tail_padding_sec") if payload.get("tail_padding_sec") is not None else 2.0),
        "wan_preset": payload.get("wan_preset") or "alto",
        "wan_steps": payload.get("wan_steps"),
        "wan_frames": payload.get("wan_frames"),
        "clip_seconds": payload.get("clip_seconds"),
        "wan_seed_base": payload.get("wan_seed_base") or 101,
        "chapters": chapters,
        "reuse_clip_job": payload.get("reuse_clip_job") or "1c0a3cba1876bf62560eb370",
        "reuse_clip_artifact": payload.get("reuse_clip_artifact") or "art_9c30e10c6b314dc8",
        "music_asset": payload.get("music_asset") or "asset_id:asset_aca0c7378737dae3",
        "outro_asset_id": payload.get("outro_asset_id"),
        "logo": payload.get("logo") if isinstance(payload.get("logo"), dict) else {"enabled": True, "asset": "innerchispa_logo_badge.png", "position": "top-right", "width": 132, "opacity": 0.92, "margin": 34},
        "max_inference_budget": payload.get("max_inference_budget", 0),
        "local_models_only": bool(payload.get("local_models_only", True)),
        "review_policy": payload.get("review_policy") or "private_review_required",
        "publication_policy": payload.get("publication_policy") or "never_auto_publish",
        "authorization": payload.get("authorization") if isinstance(payload.get("authorization"), dict) else {"owner_approved": bool(payload.get("owner_approved", False))},
    }
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO productions(id, project_id, title, scope, status, stage, progress, config_json, state_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (pid, config["project_id"], config["title"], scope, "created", "VALIDATING", 0, json.dumps(config, ensure_ascii=False), json.dumps({"stages": {}, "shots": [], "artifacts": {}}, ensure_ascii=False), now, now),
        )
    _event(pid, "created", stage="VALIDATING", data={"project_id": config["project_id"], "scope": scope, "target_seconds": target_seconds})
    return {"ok": True, "production_id": pid, "status": "created", "stage": "VALIDATING", "stages": STAGES, "target_seconds": target_seconds, "visual_profile": visual_profile, "estimate": _estimate(scope, target_seconds, visual_profile), "poll_after_sec": 3}


def _estimate(scope: str, target_seconds: float, visual_profile: str = "cinematic") -> dict[str, Any]:
    if scope.startswith("demo"):
        clips = 5
    elif visual_profile in LOCAL_VISUAL_PROFILES:
        clips = max(1, int(math.ceil(target_seconds / 6.0 - 1e-6)))
    else:
        clips = max(1, int((target_seconds + 4.9) // 5.04))
    gpu = "Intel 1.4 ComfyUI images + FFmpeg; AMD/Wan not used" if visual_profile in LOCAL_VISUAL_PROFILES else "Intel 1.4 Kokoro/FFmpeg; AMD 1.5 Wan on demand"
    return {"reuse_existing_clips": scope.startswith("demo"), "planned_clips": clips, "visual_profile": visual_profile, "gpu": gpu, "estimated_wall_sec": "2-4 min demo; local images depend on shot count", "external_credit_budget": 0}


def update_production(pid: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Update configuration of a non-running production without losing checkpoints."""
    p = _get(pid)
    if not p:
        return {"ok": False, "error": "production_not_found"}
    if p["status"] in {"queued", "validating", "planning", "narration", "visuals", "assembly", "quality_check", "export"}:
        return {"ok": False, "error": "production_running_pause_or_cancel_first", "status": p["status"], "recovery": "Pausa/cancela antes de reconfigurar."}
    cfg = p.get("config") or {}
    state = p.get("state") or {}
    if payload.get("visual_profile") or payload.get("profile") or payload.get("audiovisual_profile"):
        vp = normalise_visual_profile(payload.get("visual_profile") or payload.get("profile") or payload.get("audiovisual_profile"))
        if vp not in VISUAL_PROFILES:
            return {"ok": False, "error": "invalid_visual_profile", "allowed": list(VISUAL_PROFILES)}
        cfg["visual_profile"] = vp
        cfg["visual_engine"] = VISUAL_PROFILES[vp]["engine"]
        if not payload.get("resolution"):
            cfg["resolution"] = dict(VISUAL_PROFILES[vp]["default_resolution"])
    if payload.get("resolution") is not None:
        if isinstance(payload.get("resolution"), dict):
            cfg["resolution"] = {"width": int(payload["resolution"].get("width") or cfg.get("resolution", {}).get("width") or 1280), "height": int(payload["resolution"].get("height") or cfg.get("resolution", {}).get("height") or 704)}
    for key in ("title", "subtitle", "language", "voice_id", "voice_selection_reason", "image_quality", "local_motion", "transition", "outro_asset_id", "music_asset", "art_style", "tenant_id"):
        if key in payload and payload.get(key) is not None:
            cfg[key] = payload.get(key)
    for key in ("target_seconds", "voice_speed", "tail_padding_sec"):
        if key in payload and payload.get(key) is not None:
            cfg[key] = float(payload[key])
    for key in ("pause_ms", "paragraph_pause_ms", "lead_in_ms", "tail_ms", "transition_sec"):
        if key in payload and payload.get(key) is not None:
            cfg[key] = int(payload[key]) if key != "transition_sec" else float(payload[key])
    if "fit_to_narration" in payload:
        cfg["fit_to_narration"] = bool(payload.get("fit_to_narration"))
    if isinstance(payload.get("chapters"), list) and payload["chapters"]:
        chapters = _normalise_chapters({"chapters": payload["chapters"]}, total_seconds=float(cfg.get("target_seconds") or 0) if cfg.get("scope") == "full" else None)
        cfg["chapters"] = chapters
    elif cfg.get("chapters") and cfg.get("scope") == "full" and cfg.get("target_seconds"):
        cfg["chapters"] = _normalise_chapters({"chapters": cfg["chapters"]}, total_seconds=float(cfg["target_seconds"]))
    if isinstance(payload.get("authorization"), dict):
        cfg["authorization"] = payload["authorization"]
    elif "owner_approved" in payload:
        cfg["authorization"] = {"owner_approved": bool(payload.get("owner_approved"))}
    # Reconfiguration invalidates downstream plan/assembly, but keeps local image/motion checkpoints if present.
    preserved_visuals = state.get("local_visual_jobs") if isinstance(state.get("local_visual_jobs"), dict) else None
    state = {"stages": {}, "shots": [], "artifacts": {}}
    if preserved_visuals:
        state["local_visual_jobs"] = preserved_visuals
    _update(pid, config=cfg, state=state, status="created", stage="VALIDATING", progress=0, result=None, error=None)
    _event(pid, "updated", stage="VALIDATING", data={"target_seconds": cfg.get("target_seconds"), "visual_profile": cfg.get("visual_profile"), "voice_id": cfg.get("voice_id"), "voice_speed": cfg.get("voice_speed")})
    return {"ok": True, "production_id": pid, "status": "created", "stage": "VALIDATING", "config": cfg, "estimate": _estimate(cfg.get("scope", "full"), float(cfg.get("target_seconds") or 0), cfg.get("visual_profile") or "cinematic")}


def validate_production(pid: str) -> dict[str, Any]:
    p = _get(pid)
    if not p:
        return {"ok": False, "error": "production_not_found"}
    cfg = p["config"]
    profile = normalise_visual_profile(cfg.get("visual_profile") or "cinematic")
    local_profile = profile in LOCAL_VISUAL_PROFILES
    checks: dict[str, Any] = {}
    health = _studio("GET", "/health", timeout=8)
    caps = _studio("GET", "/api/video/capabilities", timeout=10)
    gpu = _studio("GET", "/api/gpu/state", timeout=10)
    checks["studio_health"] = {"ok": bool(health.get("ok")), "renderer_ready": health.get("renderer_ready")}
    checks["visual_profile"] = {"ok": profile in VISUAL_PROFILES, "selected": profile, "engine": VISUAL_PROFILES.get(profile, {}).get("engine"), "uses_wan": VISUAL_PROFILES.get(profile, {}).get("uses_wan"), "uses_amd": VISUAL_PROFILES.get(profile, {}).get("uses_amd")}
    if local_profile:
        local_caps = _studio("GET", "/api/video/local-visuals/capabilities", timeout=10)
        comfy = local_caps.get("comfy") or {}
        checks["local_visuals"] = {"ok": bool(local_caps.get("ok")) and bool(comfy.get("ok")) and bool(comfy.get("checkpoint_installed")), "engine": local_caps.get("engine"), "comfy": comfy}
        checks["video_ai"] = {"ok": True, "required": False, "skipped": True, "reason": f"visual_profile={profile} usa imágenes locales ComfyUI Intel; no requiere Wan ni AMD"}
        checks["gpu"] = {"ok": bool(gpu.get("ok")) and bool((gpu.get("intel") or {}).get("comfyui_ok")), "required_node": "intel-1.4", "intel_comfyui": (gpu.get("intel") or {}).get("comfyui_ok"), "amd_required": False}
    else:
        checks["local_visuals"] = {"ok": True, "required": False, "skipped": True, "reason": f"visual_profile={profile} usa motor generativo"}
        checks["video_ai"] = {"ok": bool((caps.get("video_ai") or {}).get("available")), "label": (caps.get("video_ai") or {}).get("label"), "presets": list((caps.get("video_ai") or {}).get("presets", {}).keys())}
        checks["gpu"] = {"ok": bool(gpu.get("ok")), "active_profile": gpu.get("active_profile"), "amd_vllm": (gpu.get("amd") or {}).get("vllm_ok"), "intel_comfyui": (gpu.get("intel") or {}).get("comfyui_ok")}
    voices = (caps.get("narration") or {}).get("voices") or []
    checks["narration"] = {"ok": bool((caps.get("narration") or {}).get("available")) and cfg["voice_id"] in voices, "voice_id": cfg["voice_id"], "language": cfg.get("language"), "speed": cfg.get("voice_speed"), "available_voices": voices}
    checks["editing"] = {"ok": bool((caps.get("editing") or {}).get("available")), "features": (caps.get("editing") or {}).get("features")}
    chapter_sum = round(sum(float(c.get("target_seconds") or 0) for c in (cfg.get("chapters") or [])), 3)
    target = float(cfg.get("target_seconds") or 0)
    chapters_ok = len(cfg.get("chapters") or []) >= 1 and (target <= 0 or abs(chapter_sum - target) <= max(0.25, target * 0.01))
    checks["chapters"] = {"ok": chapters_ok, "count": len(cfg.get("chapters") or []), "target_seconds": chapter_sum, "production_target_seconds": target, "tolerance_sec": round(max(0.25, target * 0.01), 3)}
    reuse_ok = True
    reuse_errors = []
    if cfg["scope"].startswith("demo"):
        for aid in ("asset_99982486a063356d", "asset_0516ce972802b1d4", "asset_aca0c7378737dae3"):
            r = _studio("GET", f"/api/video/assets/{aid}", timeout=8)
            if not r.get("ok"):
                reuse_ok = False
                reuse_errors.append(aid)
        job = _studio("GET", f"/api/video/jobs/{cfg['reuse_clip_job']}", timeout=8)
        if not job.get("ok"):
            reuse_ok = False
            reuse_errors.append(cfg["reuse_clip_job"])
    checks["reuse_assets"] = {"ok": reuse_ok, "missing": reuse_errors}
    ok = all(bool(v.get("ok")) for v in checks.values())
    blocking = [k for k, v in checks.items() if not v.get("ok")]
    recovery = {
        "studio_health": "Revisar inneros-local-studio.service en Intel 1.4.",
        "visual_profile": "Usar express|balanced_cinematic|cinematic|maximum.",
        "local_visuals": "Revisar ComfyUI Intel :8188 y checkpoint RealVisXL_V5.0_fp16.safetensors.",
        "video_ai": "El perfil elegido requiere Wan/AMD; usar express o balanced_cinematic para producción local de imágenes.",
        "gpu": "Revisar gpu_manager/ComfyUI Intel; no detener Qwen si el perfil es local.",
        "narration": "Usar una voz del catálogo compatible con el idioma; para inglés kokoro:am_michael.",
        "editing": "Revisar FFmpeg/editor del Studio.",
        "chapters": "Alinear suma de target_seconds de capítulos con target_seconds de producción (target_seconds es canónico).",
    }
    report = {"ok": ok, "production_id": pid, "checks": checks, "blocking": blocking, "recovery": {k: recovery[k] for k in blocking if k in recovery}, "checked_at": _now()}
    _event(pid, "validated", stage="VALIDATING", data={"ok": ok, "blocking": report["blocking"]})
    return report


def start_production(pid: str) -> dict[str, Any]:
    p = _get(pid)
    if not p:
        return {"ok": False, "error": "production_not_found"}
    if p["status"] in {"cancelled", "private_review"}:
        return {"ok": False, "error": "production_not_startable", "status": p["status"]}
    _update(pid, status="queued", error=None)
    _event(pid, "started", stage=p["stage"])
    return {"ok": True, "production_id": pid, "status": "queued", "stage": p["stage"], "poll_after_sec": 3}


def pause_production(pid: str) -> dict[str, Any]:
    p = _get(pid)
    if not p:
        return {"ok": False, "error": "production_not_found"}
    if p["status"] in {"private_review", "cancelled", "failed"}:
        return {"ok": False, "error": "production_not_pauseable", "status": p["status"]}
    _update(pid, status="paused")
    _event(pid, "paused", stage=p["stage"])
    return {"ok": True, "production_id": pid, "status": "paused", "stage": p["stage"]}


def resume_production(pid: str) -> dict[str, Any]:
    p = _get(pid)
    if not p:
        return {"ok": False, "error": "production_not_found"}
    if p["status"] != "paused":
        return {"ok": False, "error": "production_not_paused", "status": p["status"]}
    _update(pid, status="queued")
    _event(pid, "resumed", stage=p["stage"])
    return {"ok": True, "production_id": pid, "status": "queued", "stage": p["stage"]}


def retry_production(pid: str) -> dict[str, Any]:
    p = _get(pid)
    if not p:
        return {"ok": False, "error": "production_not_found"}
    if p["status"] not in {"failed", "paused", "cancelled"}:
        return {"ok": False, "error": "production_not_retryable", "status": p["status"]}
    _update(pid, status="queued", error=None)
    _event(pid, "retry", stage=p["stage"])
    return {"ok": True, "production_id": pid, "status": "queued", "stage": p["stage"]}


def cancel_production(pid: str) -> dict[str, Any]:
    p = _get(pid)
    if not p:
        return {"ok": False, "error": "production_not_found"}
    state = p.get("state") or {}
    job_id = state.get("active_job_id")
    if job_id:
        _studio("POST", f"/api/video/jobs/{job_id}/cancel", {}, timeout=15)
    _update(pid, status="cancelled")
    _event(pid, "cancelled", stage=p["stage"], data={"active_job_id": job_id})
    return {"ok": True, "production_id": pid, "status": "cancelled"}


def production_status(pid: str) -> dict[str, Any]:
    p = _get(pid)
    if not p:
        return {"ok": False, "error": "production_not_found"}
    with _connect() as conn:
        events = [dict(r) for r in conn.execute("SELECT at, stage, event, data_json FROM production_events WHERE production_id=? ORDER BY id DESC LIMIT 20", (pid,)).fetchall()]
    return {"ok": True, "production": {k: p.get(k) for k in ("id", "project_id", "title", "scope", "status", "stage", "progress", "error", "created_at", "updated_at")}, "state": p.get("state"), "result": p.get("result"), "events": list(reversed(events))}


def list_productions(limit: int = 30) -> dict[str, Any]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT id, project_id, title, scope, status, stage, progress, created_at, updated_at FROM productions ORDER BY created_at DESC LIMIT ?", (max(1, min(int(limit), 100)),)).fetchall()
    return {"ok": True, "productions": [dict(r) for r in rows]}


def _wait_job(job_id: str, pid: str, stage_name: str) -> dict[str, Any]:
    deadline = time.time() + JOB_TIMEOUT
    while time.time() < deadline:
        p = _get(pid)
        if not p or p["status"] == "cancelled":
            raise RuntimeError("production_cancelled")
        if p and p["status"] == "paused":
            raise RuntimeError("production_paused")
        r = _studio("GET", f"/api/video/jobs/{job_id}", timeout=15)
        job = r.get("job") if isinstance(r, dict) else None
        if not job:
            raise RuntimeError(f"job_lookup_failed:{job_id}:{r.get('error')}")
        st = job.get("status")
        progress = float(job.get("progress") or 0)
        current_progress = float((_get(pid) or {}).get("progress") or 0)
        new_progress = max(current_progress, min(95.0, max(0.0, progress)))
        if new_progress > current_progress:
            _update(pid, progress=new_progress)
        if st == "finished":
            _event(pid, "job_finished", stage=stage_name, data={"job_id": job_id, "result": job.get("result")})
            return job
        if st in {"failed", "cancelled"}:
            raise RuntimeError(f"job_{st}:{job.get('error') or job_id}")
        time.sleep(POLL_SEC)
    raise RuntimeError(f"job_timeout:{job_id}")


def _stage(pid: str, stage: str, status: str = "running") -> None:
    _update(pid, stage=stage, status=status)
    _event(pid, "stage", stage=stage, data={"status": status})


def _run_stage_validate(p: dict[str, Any]) -> None:
    _stage(p["id"], "VALIDATING", "validating")
    rep = validate_production(p["id"])
    if not rep.get("ok"):
        raise RuntimeError("preflight_failed:" + ",".join(rep.get("blocking") or []))
    state = p.get("state") or {}
    state.setdefault("stages", {})["VALIDATING"] = {"status": "done", "at": _now(), "report": rep}
    _update(p["id"], state=state, progress=10)


def _run_stage_planning(p: dict[str, Any]) -> None:
    _stage(p["id"], "PLANNING", "planning")
    cfg = p["config"]
    chapters = cfg.get("chapters") or []
    state = p.get("state") or {}
    profile = normalise_visual_profile(cfg.get("visual_profile") or "cinematic")
    if cfg["scope"].startswith("demo"):
        ch = chapters[0]
        clips = [f"job:{cfg['reuse_clip_job']}", "asset_id:asset_99982486a063356d", "asset_id:asset_0516ce972802b1d4", "asset_id:asset_99982486a063356d", "asset_id:asset_0516ce972802b1d4"]
        plan = {
            "scope": "demo_25s", "target_seconds": 25,
            "chapter": {"index": ch.get("chapter_index", 1), "title": ch.get("title"), "narration": ch.get("narration")},
            "narration_text": ch.get("narration"),
            "clips": clips, "transition": "fade", "transition_sec": 0.45,
            "music": cfg["music_asset"], "logo": cfg.get("logo"),
            "note": "Demo 25s reutiliza el clip Wan existente art_9c30e10c6b314dc8 y clips InnerSpark existentes; no regenera video.",
        }
    elif profile in LOCAL_VISUAL_PROFILES:
        shots: list[dict[str, Any]] = []
        target = float(cfg.get("target_seconds") or sum(float(c.get("target_seconds") or 0) for c in chapters))
        desired_clip = float(cfg.get("clip_seconds") or 6.0)
        transition = str(cfg.get("transition") or "fade").lower()
        tsec = float(cfg.get("transition_sec") if cfg.get("transition_sec") is not None else 0.45)
        if transition not in {"cut", "fade", "fadeblack", "wipeleft", "smoothleft"}:
            transition = "fade"
        counts = [max(1, int(math.ceil(float(ch.get("target_seconds") or 0) / desired_clip - 1e-6))) for ch in chapters]
        total_shots = sum(counts)
        extra = 0.0 if transition == "cut" else tsec * max(0, total_shots - 1)
        adjusted_total = target + extra
        factor = adjusted_total / target if target > 0 else 1.0
        idx = 0
        for ch, n in zip(chapters, counts):
            ch_target = float(ch.get("target_seconds") or 0)
            per_shot = round((ch_target * factor) / max(1, n), 3)
            keyframes = ch.get("keyframes") if isinstance(ch.get("keyframes"), list) else []
            for i in range(n):
                kf = keyframes[i % len(keyframes)] if keyframes and isinstance(keyframes[i % len(keyframes)], dict) else {}
                prompt = str(kf.get("prompt") or kf.get("motion_prompt") or ch.get("visual_prompt") or "cinematic cosmic documentary still")
                shot = {
                    "chapter_index": ch.get("chapter_index"),
                    "chapter_title": ch.get("title"),
                    "shot_index": i + 1,
                    "prompt": prompt,
                    "negative_prompt": str(kf.get("negative_prompt") or ""),
                    "motion": str(kf.get("motion") or cfg.get("local_motion") or "auto"),
                    "seconds": per_shot,
                    "seed": int(kf.get("seed") if kf.get("seed") is not None else (int(cfg.get("wan_seed_base") or 101) + idx)),
                    "render_mode": "local",
                    "status": "planned",
                }
                if kf.get("asset_id"):
                    shot["image_asset_id"] = kf["asset_id"]
                if kf.get("id") or kf.get("keyframe_id"):
                    shot["keyframe_id"] = kf.get("id") or kf.get("keyframe_id")
                shots.append(shot)
                idx += 1
        plan = {
            "scope": "full", "target_seconds": target, "adjusted_timeline_seconds": round(adjusted_total, 3),
            "visual_profile": profile, "visual_engine": "local_stills", "chapters": chapters, "shots": shots,
            "narration_text": "\n\n".join(str(ch.get("narration") or "") for ch in chapters),
            "clips": [], "transition": transition, "transition_sec": tsec,
            "music": cfg["music_asset"], "logo": cfg.get("logo"),
            "note": f"{profile}: local ComfyUI Intel images + FFmpeg camera motion; no Wan, no AMD switch.",
        }
    else:
        shots = []
        clip_sec = float(cfg.get("clip_seconds") or 5.04)
        for ch in chapters:
            n = max(1, int((float(ch["target_seconds"]) + clip_sec - 0.14) // clip_sec))
            keyframes = ch.get("keyframes") if isinstance(ch.get("keyframes"), list) else []
            for i in range(n):
                kf = keyframes[i % len(keyframes)] if keyframes else None
                shot = {"chapter_index": ch.get("chapter_index"), "shot_index": i + 1, "prompt": (kf.get("motion_prompt") if isinstance(kf, dict) and kf.get("motion_prompt") else ch.get("visual_prompt")), "seconds": clip_sec, "status": "planned"}
                if isinstance(kf, dict) and kf.get("asset_id"):
                    shot["asset_id"] = kf["asset_id"]
                    shot["keyframe_id"] = kf.get("id") or kf.get("keyframe_id")
                shots.append(shot)
        plan = {
            "scope": "full", "target_seconds": cfg["target_seconds"], "visual_profile": profile, "chapters": chapters, "shots": shots,
            "narration_text": "\n\n".join(str(ch.get("narration") or "") for ch in chapters),
            "clips": [], "transition": "fade", "transition_sec": 0.45,
            "music": cfg["music_asset"], "logo": cfg.get("logo"),
            "note": "Full production plan; Wan on-demand per shot, reusing existing clips where possible.",
        }
    state["plan"] = plan
    state.setdefault("stages", {})["PLANNING"] = {"status": "done", "at": _now(), "clips": len(plan.get("clips") or []), "shots": len(plan.get("shots") or [])}
    _update(p["id"], state=state, progress=20)
    _event(p["id"], "planned", stage="PLANNING", data={"scope": cfg["scope"], "visual_profile": profile, "clips": len(plan.get("clips") or []), "shots": len(plan.get("shots") or []), "planned_timeline_sec": plan.get("adjusted_timeline_seconds") or plan.get("target_seconds")})


def _run_stage_narration(p: dict[str, Any]) -> None:
    _stage(p["id"], "NARRATION", "narration")
    state = p.get("state") or {}
    plan = state.get("plan") or {}
    if state.get("narration_job_id") and state.get("narration_result"):
        _update(p["id"], progress=35)
        return
    body = {
        "title": f"{p['title']} · narración", "text": plan.get("narration_text") or "",
        "voice_id": p["config"]["voice_id"], "language": p["config"].get("language", "es"),
        "speed": float(p["config"].get("voice_speed") if p["config"].get("voice_speed") is not None else 1.05),
        "pause_ms": int(p["config"].get("pause_ms") if p["config"].get("pause_ms") is not None else 180),
        "paragraph_pause_ms": int(p["config"].get("paragraph_pause_ms") if p["config"].get("paragraph_pause_ms") is not None else 800),
        "lead_in_ms": int(p["config"].get("lead_in_ms") or 0),
        "tail_ms": int(p["config"].get("tail_ms") or 0),
        "project_id": p["config"].get("project_id") or None,
    }
    r = _studio("POST", "/api/video/narration/jobs", body, timeout=30)
    job = r.get("job") or {}
    jid = job.get("id")
    if not jid:
        raise RuntimeError(f"narration_submit_failed:{r.get('error')}")
    state["active_job_id"] = jid
    state["narration_job_id"] = jid
    _update(p["id"], state=state, progress=25)
    _event(p["id"], "narration_submitted", stage="NARRATION", data={"job_id": jid, "voice_id": body["voice_id"]})
    done = _wait_job(jid, p["id"], "NARRATION")
    res = done.get("result") or {}
    narration_duration = float(res.get("duration_sec") or 0.0)
    state["narration_result"] = {"job_id": jid, "duration_sec": res.get("duration_sec"), "cues": res.get("cues") or [], "path": res.get("path"), "srt_path": res.get("srt_path"), "voice_id": res.get("voice_id"), "language": res.get("language"), "speed": res.get("speed"), "voice_locked": True, "alignment": res.get("alignment")}
    cfg = p["config"]
    profile = normalise_visual_profile(cfg.get("visual_profile") or "cinematic")
    if profile in LOCAL_VISUAL_PROFILES and cfg.get("scope") == "full" and narration_duration > 0 and plan.get("shots"):
        original_target = float(cfg.get("target_seconds") or 0)
        desired = max(original_target, narration_duration + float(cfg.get("tail_padding_sec") if cfg.get("tail_padding_sec") is not None else 2.0))
        plan["narration_duration_sec"] = round(narration_duration, 3)
        plan["fit_to_narration_applied"] = bool(cfg.get("fit_to_narration", True))
        if cfg.get("fit_to_narration", True) and original_target > 0 and desired > original_target + 0.05:
            transition = str(plan.get("transition") or "fade")
            tsec = float(plan.get("transition_sec") or 0.45)
            n = len(plan.get("shots") or [])
            extra = 0.0 if transition == "cut" else tsec * max(0, n - 1)
            current_sum = sum(float(s.get("seconds") or 0) for s in plan["shots"])
            new_sum = desired + extra
            factor = new_sum / current_sum if current_sum > 0 else 1.0
            for shot in plan["shots"]:
                shot["seconds"] = round(float(shot.get("seconds") or 0) * factor, 3)
                shot["adjusted_for_narration"] = True
            plan["target_seconds"] = round(desired, 3)
            plan["adjusted_timeline_seconds"] = round(new_sum, 3)
            plan["adjustment_reason"] = "narration_longer_than_target"
            cfg["effective_target_seconds"] = round(desired, 3)
        else:
            cfg["effective_target_seconds"] = round(original_target, 3)
            plan["adjusted_timeline_seconds"] = round(sum(float(s.get("seconds") or 0) for s in plan["shots"]) - (0.0 if plan.get("transition") == "cut" else float(plan.get("transition_sec") or 0.45) * max(0, len(plan["shots"]) - 1)), 3)
        state["plan"] = plan
    state["active_job_id"] = None
    state.setdefault("stages", {})["NARRATION"] = {"status": "done", "at": _now(), "job_id": jid, "duration_sec": res.get("duration_sec"), "cues": len(res.get("cues") or []), "voice_locked": True, "voice_id": res.get("voice_id")}
    _update(p["id"], config=cfg, state=state, progress=40)


def _run_local_stills_visuals(p: dict[str, Any], state: dict[str, Any], plan: dict[str, Any]) -> None:
    """Express / Balanced Cinematic: ComfyUI Intel stills + local FFmpeg motion.

    Never acquires the AMD GPU lease and never calls Wan. Every generated image
    and motion clip is checkpointed by asset_id, so pause/retry/restart reuses
    finished assets without regenerating them.
    """
    cfg = p["config"]
    profile = normalise_visual_profile(cfg.get("visual_profile") or "express")
    shots = plan.get("shots") or []
    jobs = state.get("local_visual_jobs") if isinstance(state.get("local_visual_jobs"), dict) else {}
    plan["clips"] = []
    res_cfg = cfg.get("resolution") or {}
    width = int(res_cfg.get("width") or 1920)
    height = int(res_cfg.get("height") or 1080)
    fps = int(cfg.get("fps") or 24)
    project_id = cfg.get("project_id") or ""
    tenant_id = cfg.get("tenant_id") or "innerchispa"
    quality = cfg.get("image_quality") or "cinematic"
    motion_modes = ["zoom_in", "pan_right", "parallax", "zoom_out", "diagonal", "pan_left", "tilt_up"]
    generated_images = 0
    generated_clips = 0
    for idx, shot in enumerate(shots):
        cur = _get(p["id"])
        if cur and cur.get("status") == "paused":
            raise RuntimeError("production_paused")
        key = f"{shot.get('chapter_index')}_{shot.get('shot_index')}"
        item = dict(jobs.get(key) or {})
        clip_id = str(item.get("clip_asset_id") or "")
        if clip_id and not _studio("GET", f"/api/video/assets/{clip_id}", timeout=10).get("ok"):
            item.pop("clip_asset_id", None)
            clip_id = ""
        image_id = str(item.get("image_asset_id") or shot.get("image_asset_id") or "")
        if image_id and not _studio("GET", f"/api/video/assets/{image_id}", timeout=10).get("ok"):
            if shot.get("image_asset_id") == image_id:
                raise RuntimeError(f"provided_image_asset_missing:{image_id}")
            item.pop("image_asset_id", None)
            image_id = ""
        if not clip_id:
            if not image_id:
                _update(p["id"], state=state, progress=min(55, 40 + int(idx / max(1, len(shots)) * 15)))
                _event(p["id"], "local_image_generating", stage="VISUALS", data={"shot": key, "index": idx + 1, "total": len(shots), "seed": shot.get("seed")})
                r = _studio(
                    "POST",
                    "/api/video/local-visuals/images/generate",
                    {
                        "prompt": shot.get("prompt") or "cinematic cosmic documentary still",
                        "negative_prompt": shot.get("negative_prompt") or "",
                        "art_style": cfg.get("art_style") or "cinematic",
                        "quality_profile": quality,
                        "aspect": "16:9" if width >= height else "9:16",
                        "seed": int(shot.get("seed") or 42),
                        "project_id": project_id,
                        "tenant_id": tenant_id,
                        "filename": f"{p['id']}_{key}_img.png",
                        "use_cache": True,
                    },
                    timeout=600,
                )
                if not r.get("ok") or not r.get("asset_id"):
                    raise RuntimeError(f"local_image_generate_failed:{r.get('error') or 'unknown'}")
                image_id = str(r["asset_id"])
                generated_images += 1
                item.update({"image_asset_id": image_id, "image_sha256": r.get("sha256"), "image_width": r.get("width"), "image_height": r.get("height"), "image_model": r.get("model"), "image_quality": quality, "image_seed": shot.get("seed"), "image_cache_hit": bool(r.get("cache_hit"))})
            else:
                item.setdefault("image_reused", True)
            motion = str(shot.get("motion") or cfg.get("local_motion") or "auto")
            if motion == "auto":
                motion = motion_modes[idx % len(motion_modes)]
            _update(p["id"], state=state, progress=min(58, 40 + int((idx + 0.5) / max(1, len(shots)) * 15)))
            _event(p["id"], "local_motion_rendering", stage="VISUALS", data={"shot": key, "image_asset_id": image_id, "motion": motion, "seconds": shot.get("seconds")})
            m = _studio(
                "POST",
                "/api/video/local-visuals/motion/render",
                {
                    "image_asset_id": image_id,
                    "duration_sec": float(shot.get("seconds") or 6.0),
                    "width": width,
                    "height": height,
                    "fps": fps,
                    "motion": motion,
                    "project_id": project_id,
                    "tenant_id": tenant_id,
                    "filename": f"{p['id']}_{key}_motion.mp4",
                },
                timeout=600,
            )
            if not m.get("ok") or not m.get("asset_id"):
                raise RuntimeError(f"local_motion_render_failed:{m.get('error') or 'unknown'}")
            clip_id = str(m["asset_id"])
            generated_clips += 1
            item.update({"clip_asset_id": clip_id, "clip_sha256": m.get("sha256"), "motion": m.get("motion"), "duration_sec": m.get("duration_sec"), "width": m.get("width"), "height": m.get("height"), "fps": m.get("fps"), "render_status": "finished"})
        else:
            item.setdefault("clip_reused", True)
        jobs[key] = item
        state["local_visual_jobs"] = jobs
        plan["clips"].append(f"asset_id:{clip_id}")
        state["plan"] = plan
        _update(p["id"], state=state, progress=min(59, 40 + int((idx + 1) / max(1, len(shots)) * 15)))
        _event(p["id"], "local_shot_ready", stage="VISUALS", data={"shot": key, "image_asset_id": item.get("image_asset_id"), "clip_asset_id": clip_id, "motion": item.get("motion")})
        cur = _get(p["id"])
        if cur and cur.get("status") == "paused":
            raise RuntimeError("production_paused")
    state.setdefault("stages", {})["VISUALS"] = {"status": "done", "at": _now(), "mode": "local_stills", "profile": profile, "clips": len(plan["clips"]), "images_generated_this_run": generated_images, "clips_generated_this_run": generated_clips, "gpu_lease_used": False, "wan_used": False}
    state["plan"] = plan
    _update(p["id"], state=state, progress=60)
    _event(p["id"], "visuals_local_done", stage="VISUALS", data={"profile": profile, "clips": len(plan["clips"]), "images_generated_this_run": generated_images, "clips_generated_this_run": generated_clips, "wan_used": False, "amd_switched": False})


def _run_stage_visuals(p: dict[str, Any]) -> None:
    _stage(p["id"], "VISUALS", "visuals")
    state = p.get("state") or {}
    plan = state.get("plan") or {}
    if p["config"]["scope"].startswith("demo"):
        state.setdefault("stages", {})["VISUALS"] = {"status": "done", "at": _now(), "mode": "reused_existing_assets", "clips": len(plan.get("clips") or [])}
        _update(p["id"], state=state, progress=55)
        _event(p["id"], "visuals_reused", stage="VISUALS", data={"clips": plan.get("clips")})
        return
    profile = normalise_visual_profile(p["config"].get("visual_profile") or "cinematic")
    if profile in LOCAL_VISUAL_PROFILES:
        _run_local_stills_visuals(p, state, plan)
        return
    # Full production: generate Wan on-demand per planned shot, checkpointing
    # after every clip so retry/resume never regenerates a valid clip.
    jobs = state.get("wan_jobs") if isinstance(state.get("wan_jobs"), dict) else {}
    plan["clips"] = []
    shots = plan.get("shots") or []
    saved_batch = state.get("lease_batch") if isinstance(state.get("lease_batch"), dict) else {}
    preferred_holder = str(saved_batch.get("holder") or "").strip()
    batch: dict[str, Any] = {"token": "", "holder": "", "clips": 0, "started": 0.0}

    def _attach_batch(holder: str, token: str) -> None:
        batch.update({"token": token, "holder": holder, "clips": 0, "started": time.time()})
        state["lease_batch"] = {"holder": holder, "started_at": _now()}

    def _start_batch() -> None:
        nonlocal preferred_holder
        holder = preferred_holder or f"creatorcore_batch_{p['id'][-8:]}_{int(time.time())}"
        data = _lease_acquire(holder)
        preferred_holder = ""
        _attach_batch(holder, str(data["lease_token"]))
        _event(p["id"], "gpu_batch_acquired", stage="VISUALS", data={"holder": holder, "batch_clips": LEASE_BATCH_CLIPS, "batch_max_sec": LEASE_BATCH_MAX_SEC, "reused": bool(data.get("reused"))})

    def _close_batch(reason: str) -> None:
        if batch.get("token"):
            code, data = _lease_release(batch["token"], reason)
            _event(p["id"], "gpu_batch_released", stage="VISUALS", data={"holder": batch.get("holder"), "reason": reason, "clips": batch.get("clips"), "status": code, "vllm_healthy": bool((data.get("result") or {}).get("vllm_healthy_after_restore")) if isinstance(data, dict) else None})
        batch.update({"token": "", "holder": "", "clips": 0, "started": 0.0})
        state.pop("lease_batch", None)

    try:
        for idx, shot in enumerate(shots):
            key = f"{shot.get('chapter_index')}_{shot.get('shot_index')}"
            item = jobs.get(key)
            if item and item.get("job_id") and not item.get("result"):
                # Resume/retry after a pause or stale worker: never submit a
                # duplicate Wan job. Adopt a finished job or keep waiting for a
                # still-running one; only replace failed/cancelled jobs.
                probe = _studio("GET", f"/api/video/jobs/{item['job_id']}", timeout=15)
                job_now = probe.get("job") if isinstance(probe, dict) else None
                if job_now and job_now.get("status") == "finished":
                    item["result"] = job_now.get("result") or {}
                elif job_now and job_now.get("status") in {"queued", "running"}:
                    grp = str((job_now.get("params") or {}).get("gpu_lease_group") or "").strip()
                    if grp and not batch.get("token"):
                        try:
                            data = _lease_acquire(grp, wait_sec=45.0)
                            _attach_batch(grp, str(data["lease_token"]))
                            _event(p["id"], "gpu_batch_attached", stage="VISUALS", data={"holder": grp, "job_id": item["job_id"]})
                        except Exception:
                            pass
                    state["active_job_id"] = item["job_id"]
                    _update(p["id"], state=state)
                    done = _wait_job(item["job_id"], p["id"], "VISUALS")
                    item["result"] = done.get("result") or {}
                    if grp and batch.get("holder") == grp:
                        batch["clips"] = int(batch.get("clips") or 0) + 1
                else:
                    item = None
                    jobs.pop(key, None)
            if not item or not item.get("result"):
                # Rotate the warm lease before the batch limit, or when the
                # hard time budget is reached, so renewals never hit MAX_TTL
                # in the middle of a clip.
                if batch.get("token") and (int(batch.get("clips") or 0) >= LEASE_BATCH_CLIPS or (time.time() - float(batch.get("started") or 0)) >= LEASE_BATCH_MAX_SEC):
                    _close_batch("production_batch_rotate")
                    state["wan_jobs"] = jobs
                    _update(p["id"], state=state)
                if not batch.get("token"):
                    _start_batch()
                else:
                    _lease_renew(str(batch["token"]))
                black_retries = 0
                while True:
                    seed_overrides = state.get("wan_seed_overrides") if isinstance(state.get("wan_seed_overrides"), dict) else {}
                    seed_base = int(p["config"].get("wan_seed_base") or 101)
                    shot_seed = int(seed_overrides.get(key) or (seed_base + idx))
                    body = {
                        "title": f"{str(p.get('title') or 'InnerSpark')[:24]} · cap{shot['chapter_index']} shot{shot['shot_index']}",
                        "prompt": shot.get("prompt") or "cinematic cosmic documentary",
                        "preset": p["config"].get("wan_preset") or "alto", "seed": shot_seed,
                        "gpu_lease_group": batch["holder"],
                    }
                    if shot.get("asset_id"):
                        body["asset_id"] = shot["asset_id"]
                    if p["config"].get("wan_steps"):
                        body["steps"] = int(p["config"]["wan_steps"])
                    if p["config"].get("wan_frames"):
                        body["frames"] = int(p["config"]["wan_frames"])
                    r = _studio("POST", "/api/video/wan/jobs", body, timeout=30)
                    job = r.get("job") or {}
                    if not job.get("id"):
                        raise RuntimeError(f"wan_submit_failed:{r.get('error')}")
                    item = {"job_id": job["id"], "shot": shot, "result": None}
                    jobs[key] = item
                    state["wan_jobs"] = jobs
                    state["active_job_id"] = job["id"]
                    _update(p["id"], state=state, progress=min(70, 40 + int(idx / max(1, len(shots)) * 30)))
                    try:
                        done = _wait_job(job["id"], p["id"], "VISUALS")
                    except RuntimeError as exc:
                        # Automatic recovery for the rare Wan 2.2 tiled-VAE
                        # failure: the job is rejected by Studio's luma QA as
                        # wan_black_frames_detected.  Keep the warm GPU lease
                        # and retry the same shot with a deterministic new seed
                        # (up to 2 times) instead of stalling the production.
                        if "wan_black_frames_detected" in str(exc) and black_retries < 2:
                            black_retries += 1
                            jobs.pop(key, None)
                            state["wan_jobs"] = jobs
                            state["active_job_id"] = None
                            new_seed = (shot_seed + 1009 * black_retries) % 2_147_483_647
                            seed_overrides[key] = new_seed
                            state["wan_seed_overrides"] = seed_overrides
                            _event(p["id"], "wan_black_retry", stage="VISUALS", data={"shot": key, "failed_job_id": job["id"], "new_seed": new_seed, "attempt": black_retries})
                            _update(p["id"], state=state)
                            if batch.get("token"):
                                _lease_renew(str(batch["token"]))
                            time.sleep(2)
                            continue
                        raise
                    break
                item["result"] = done.get("result") or {}
                batch["clips"] = int(batch.get("clips") or 0) + 1
                state["wan_jobs"] = jobs
                state["active_job_id"] = None
                _update(p["id"], state=state, progress=min(75, 40 + int((idx + 1) / max(1, len(shots)) * 35)))
            elif item and item.get("result"):
                state["wan_jobs"] = jobs
            plan["clips"].append(f"job:{item['job_id']}")
            state["plan"] = plan
            _update(p["id"], state=state)
        state["active_job_id"] = None
        state.setdefault("stages", {})["VISUALS"] = {"status": "done", "at": _now(), "jobs": len(jobs), "clips": len(plan["clips"])}
        _update(p["id"], state=state, progress=60)
    finally:
        # Always hand the GPU back: on success, pause, cancel or failure.
        try:
            _close_batch("production_visuals_finished")
        except Exception:
            pass
        try:
            cur = _get(p["id"])
            if cur and isinstance(cur.get("state"), dict) and "lease_batch" in cur["state"]:
                st = cur["state"]
                st.pop("lease_batch", None)
                _update(p["id"], state=st)
        except Exception:
            pass


def continue_full(pid: str) -> dict[str, Any]:
    """Promote a QA-passed demo to the full documentary using the same production_id."""
    p = _get(pid)
    if not p:
        return {"ok": False, "error": "production_not_found"}
    if p["status"] != "private_review":
        return {"ok": False, "error": "production_not_in_private_review", "status": p["status"]}
    if p["scope"] == "full":
        return {"ok": False, "error": "production_already_full"}
    state = p.get("state") or {}
    state["demo_snapshot"] = {"result": p.get("result"), "stages": state.get("stages"), "artifacts": state.get("artifacts")}
    state["stages"] = {"VALIDATING": (state.get("stages") or {}).get("VALIDATING", {})}
    for key in ("plan", "narration_job_id", "narration_result", "edit_job_id", "edit_result", "qa_report", "artifacts", "wan_jobs", "active_job_id"):
        state.pop(key, None)
    cfg = p["config"]
    project = _load_project(cfg.get("project_id") or "")
    if project:
        cfg["chapters"] = _normalise_chapters(project)
    cfg["scope"] = "full"
    cfg["target_seconds"] = float(sum(float(c.get("target_seconds") or 0) for c in (cfg.get("chapters") or [])) or 360)
    _update(pid, scope="full", config=cfg, state=state, status="queued", stage="VALIDATING", progress=0, result=None, error=None)
    _event(pid, "continued_full", stage="VALIDATING", data={"target_seconds": cfg["target_seconds"], "demo_artifacts_preserved": True})
    return {"ok": True, "production_id": pid, "status": "queued", "scope": "full", "target_seconds": cfg["target_seconds"], "demo_artifacts_preserved": True}


def _run_stage_assembly(p: dict[str, Any]) -> None:
    _stage(p["id"], "ASSEMBLY", "assembly")
    state = p.get("state") or {}
    plan = state.get("plan") or {}
    if state.get("edit_job_id") and state.get("edit_result"):
        _update(p["id"], progress=80)
        return
    narration = state.get("narration_result") or {}
    cues = []
    demo_limit = 25.5 if plan.get("scope") == "demo_25s" else None
    for c in narration.get("cues") or []:
        try:
            st, en = float(c.get("start", 0)), float(c.get("end", 0))
            if not (en > st) or not str(c.get("text") or "").strip():
                continue
            if demo_limit is not None:
                if st >= demo_limit - 0.05:
                    continue
                en = min(en, demo_limit)
                if en - st < 0.05:
                    continue
            cues.append({"start": st, "end": en, "text": str(c["text"])[:180]})
        except Exception:
            continue
    transition = plan.get("transition") or "fade"
    tsec = float(plan.get("transition_sec") or 0.45)
    narration_dur = float(narration.get("duration_sec") or 0)
    clips_for_edit = list(plan.get("clips") or [])
    if p["config"].get("outro_asset_id"):
        clips_for_edit.append(f"asset_id:{p['config']['outro_asset_id']}")
    planned_clips = len(clips_for_edit)
    clip_total = sum(float(s.get("seconds") or 5.04) for s in (plan.get("shots") or [])) + (8.0 if p["config"].get("outro_asset_id") else 0.0)
    # xfade/fade overlaps shorten the timeline by transition_sec per join.
    # With 72 clips and 0.45 s fades the video would be ~331 s while the
    # narration is ~359 s, truncating the voice-over and final subtitles.
    # If transitions would make the picture shorter than the narration,
    # fall back to hard cuts so the complete narration/subtitles fit.
    if transition != "cut" and planned_clips > 1 and clip_total > 0 and narration_dur > 0:
        projected = clip_total - tsec * (planned_clips - 1)
        if projected < narration_dur + 0.25:
            transition = "cut"
            _event(p["id"], "assembly_transition_adjusted", stage="ASSEMBLY", data={"from": plan.get("transition"), "to": "cut", "projected_sec": round(projected, 2), "narration_sec": round(narration_dur, 2)})
    body = {
        "title": f"{p['title']} · {plan.get('scope')}",
        "clips": clips_for_edit,
        "transition": transition,
        "transition_sec": tsec,
        "audio": f"job:{narration.get('job_id')}" if narration.get("job_id") else None,
        "music": plan.get("music") or None,
        "audio_volume": 1.0, "music_volume": 0.16,
        "subtitles": cues,
        "logo": plan.get("logo") if isinstance(plan.get("logo"), dict) else None,
        "crf": 17, "preset": "medium",
    }
    r = _studio("POST", "/api/video/edit/jobs", body, timeout=30)
    job = r.get("job") or {}
    jid = job.get("id")
    if not jid:
        raise RuntimeError(f"edit_submit_failed:{r.get('error')}")
    state["active_job_id"] = jid
    state["edit_job_id"] = jid
    _update(p["id"], state=state, progress=65)
    _event(p["id"], "edit_submitted", stage="ASSEMBLY", data={"job_id": jid, "clips": len(body["clips"]), "subtitles": len(cues)})
    done = _wait_job(jid, p["id"], "ASSEMBLY")
    res = done.get("result") or {}
    state["edit_result"] = {"job_id": jid, "path": res.get("path"), "duration_sec": res.get("duration_sec"), "size_bytes": res.get("size_bytes"), "sha256": res.get("sha256"), "width": res.get("width"), "height": res.get("height"), "fps": res.get("fps"), "srt_path": res.get("srt_path"), "manifest_path": res.get("manifest_path"), "project_path": res.get("project_path")}
    state["active_job_id"] = None
    state.setdefault("stages", {})["ASSEMBLY"] = {"status": "done", "at": _now(), "job_id": jid}
    _update(p["id"], state=state, progress=80)


def _run_stage_qa(p: dict[str, Any]) -> None:
    _stage(p["id"], "QUALITY_CHECK", "quality_check")
    state = p.get("state") or {}
    res = state.get("edit_result") or {}
    path = Path(str(res.get("path") or ""))
    report: dict[str, Any] = {"ok": False, "file_exists": path.is_file(), "job_id": res.get("job_id")}
    if path.is_file():
        report.update({"size_bytes": path.stat().st_size, "sha256": res.get("sha256"), "duration_sec": res.get("duration_sec"), "width": res.get("width"), "height": res.get("height"), "fps": res.get("fps")})
        cfg = p["config"]
        dur = float(res.get("duration_sec") or 0)
        target = float(cfg.get("effective_target_seconds") or cfg.get("target_seconds") or 0)
        if cfg["scope"].startswith("demo"):
            report["duration_ok"] = 24.0 <= dur <= 35.0
            report["duration_policy"] = "demo_24_35s"
        elif target > 0:
            low = max(10.0, target * 0.75)
            high = max(target * 1.35, target + 15.0)
            report["duration_ok"] = low <= dur <= high
            report["duration_target_sec"] = round(target, 3)
            report["duration_policy"] = f"full_target_tolerance[{low:.2f},{high:.2f}]"
        else:
            report["duration_ok"] = dur >= 300
            report["duration_policy"] = "legacy_full_min_300s"
        want_w = int((cfg.get("resolution") or {}).get("width") or 0)
        want_h = int((cfg.get("resolution") or {}).get("height") or 0)
        if want_w and want_h and (normalise_visual_profile(cfg.get("visual_profile") or "cinematic") in LOCAL_VISUAL_PROFILES or want_w >= 1920):
            report["resolution_ok"] = int(res.get("width") or 0) >= want_w and int(res.get("height") or 0) >= want_h
            report["resolution_target"] = {"width": want_w, "height": want_h}
        else:
            report["resolution_ok"] = int(res.get("width") or 0) >= 960 and int(res.get("height") or 0) >= 540
        report["subtitles_ok"] = bool(res.get("srt_path") and Path(str(res.get("srt_path"))).is_file())
        report["audio_ok"] = True  # edit result reports audio boolean; final ffprobe validation is done below if available
        try:
            probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], capture_output=True, text=True, timeout=30)
            info = json.loads(probe.stdout or "{}")
            report["ffprobe_ok"] = probe.returncode == 0
            report["streams"] = [{"codec_type": s.get("codec_type"), "codec_name": s.get("codec_name"), "width": s.get("width"), "height": s.get("height")} for s in info.get("streams") or []]
            report["audio_ok"] = any(s.get("codec_type") == "audio" for s in info.get("streams") or [])
            report["video_ok"] = any(s.get("codec_type") == "video" for s in info.get("streams") or [])
        except Exception as exc:
            report["ffprobe_error"] = str(exc)[:200]
        report["ok"] = bool(report.get("duration_ok") and report.get("resolution_ok") and report.get("audio_ok") and report.get("video_ok", False))
    state["qa_report"] = report
    state.setdefault("stages", {})["QUALITY_CHECK"] = {"status": "done" if report["ok"] else "failed", "at": _now(), "report": report}
    _update(p["id"], state=state, progress=90)
    if not report["ok"]:
        raise RuntimeError("quality_check_failed:" + json.dumps(report, ensure_ascii=False)[:300])


def _register_artifact(internal_path: str, *, filename: str, mime: str, project_id: str, job_id: str = "", source_app: str = "creatorcore.production_director", tenant_id: str = "innerchispa") -> dict[str, Any]:
    from inneros_core_runtime import universal_artifacts as ua

    return ua.register_artifact(
        internal_path=internal_path, original_filename=filename, download_filename=filename, mime_type=mime,
        tenant_id=tenant_id, project_id=project_id, job_id=job_id or "", author_agent="creatorcore.production_director",
        source_app=source_app, copy_to_managed_store=False,
    )


def _srt_from_cues(cues: list[dict[str, Any]]) -> str:
    def ts(sec: float) -> str:
        ms = max(0, int(round(float(sec) * 1000)))
        h, ms = divmod(ms, 3_600_000)
        m, ms = divmod(ms, 60_000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
    lines: list[str] = []
    for idx, c in enumerate(sorted(cues, key=lambda x: float(x.get("start") or 0)), 1):
        lines += [str(idx), f"{ts(float(c['start']))} --> {ts(float(c['end']))}", str(c.get("text") or "").strip(), ""]
    return "\n".join(lines)


def _run_stage_export(p: dict[str, Any]) -> None:
    _stage(p["id"], "EXPORT", "export")
    state = p.get("state") or {}
    res = state.get("edit_result") or {}
    art = state.get("artifacts") or {}
    project_id = str(p["config"].get("project_id") or p["project_id"] or "")
    scope_tag = "demo25s" if str(p["config"].get("scope") or "").startswith("demo") else "full"
    title_slug = re.sub(r"[^A-Za-z0-9]+", "_", str(p.get("title") or "")).strip("_")[:64] or p["id"]
    abase = f"{title_slug}_{scope_tag}"
    if not art.get("mp4"):
        reg = _register_artifact(str(res.get("path") or ""), filename=f"{abase}.mp4", mime="video/mp4", project_id=project_id, job_id=str(res.get("job_id") or ""))
        if not reg.get("ok"):
            raise RuntimeError(f"mp4_register_failed:{reg.get('error')}")
        art["mp4"] = {k: reg.get(k) for k in ("artifact_id", "filename", "size_bytes", "sha256", "download_url", "playback_url", "expires_at")}
    if not art.get("srt") and res.get("srt_path") and Path(str(res["srt_path"])).is_file():
        reg = _register_artifact(str(res["srt_path"]), filename=f"{abase}.srt", mime="application/x-subrip", project_id=project_id, job_id=str(res.get("job_id") or ""))
        if reg.get("ok"):
            art["srt"] = {k: reg.get(k) for k in ("artifact_id", "filename", "size_bytes", "sha256", "download_url", "playback_url")}
    narration = state.get("narration_result") or {}
    es_cues = state.get("subtitles_es") if isinstance(state.get("subtitles_es"), list) else []
    translations = p["config"].get("subtitle_translations") if isinstance(p["config"].get("subtitle_translations"), dict) else {}
    if not es_cues and translations:
        for c in narration.get("cues") or []:
            raw = str(c.get("text") or "").strip()
            tr = translations.get(raw) or translations.get(raw.rstrip(".!?…")) or translations.get(raw.rstrip(".!?…") + ".")
            if tr:
                es_cues.append({"start": c.get("start"), "end": c.get("end"), "text": str(tr)})
        if es_cues:
            state["subtitles_es"] = es_cues
    if es_cues and not art.get("srt_es"):
        es_path = ARTIFACT_ROOT / f"{p['id']}_subtitles_es.srt"
        ARTIFACT_ROOT.mkdir(parents=True, exist_ok=True)
        es_path.write_text(_srt_from_cues(es_cues), encoding="utf-8")
        reg = _register_artifact(str(es_path), filename=f"{abase}_subtitles_es.srt", mime="application/x-subrip", project_id=project_id, job_id=str(res.get("job_id") or ""))
        if reg.get("ok"):
            art["srt_es"] = {k: reg.get(k) for k in ("artifact_id", "filename", "size_bytes", "sha256", "download_url", "playback_url")}
    if not art.get("manifest") and res.get("manifest_path") and Path(str(res["manifest_path"])).is_file():
        reg = _register_artifact(str(res["manifest_path"]), filename=f"{abase}_manifest.json", mime="application/json", project_id=project_id, job_id=str(res.get("job_id") or ""))
        if reg.get("ok"):
            art["manifest"] = {k: reg.get(k) for k in ("artifact_id", "filename", "size_bytes", "sha256", "download_url", "playback_url")}
    narration = state.get("narration_result") or {}
    if not art.get("wav") and narration.get("path") and Path(str(narration["path"])).is_file():
        reg = _register_artifact(str(narration["path"]), filename=f"{abase}_narracion.wav", mime="audio/wav", project_id=project_id, job_id=str(narration.get("job_id") or ""))
        if reg.get("ok"):
            art["wav"] = {k: reg.get(k) for k in ("artifact_id", "filename", "size_bytes", "sha256", "download_url", "playback_url")}
    ARTIFACT_ROOT.mkdir(parents=True, exist_ok=True)
    qa_path = ARTIFACT_ROOT / f"{p['id']}_qa_report.json"
    if not art.get("qa_report"):
        qa_path.write_text(json.dumps(state.get("qa_report") or {}, ensure_ascii=False, indent=2), encoding="utf-8")
        reg = _register_artifact(str(qa_path), filename=f"{abase}_qa_report.json", mime="application/json", project_id=project_id)
        if reg.get("ok"):
            art["qa_report"] = {k: reg.get(k) for k in ("artifact_id", "filename", "size_bytes", "sha256", "download_url", "playback_url")}
    script_path = ARTIFACT_ROOT / f"{p['id']}_script.json"
    if not art.get("script"):
        script_path.write_text(json.dumps({"project_id": project_id, "title": p["title"], "chapters": p["config"].get("chapters") or []}, ensure_ascii=False, indent=2), encoding="utf-8")
        reg = _register_artifact(str(script_path), filename=f"{abase}_script.json", mime="application/json", project_id=project_id)
        if reg.get("ok"):
            art["script"] = {k: reg.get(k) for k in ("artifact_id", "filename", "size_bytes", "sha256", "download_url", "playback_url")}
    story_path = ARTIFACT_ROOT / f"{p['id']}_storyboard.json"
    if not art.get("storyboard"):
        story_path.write_text(json.dumps(state.get("plan") or {}, ensure_ascii=False, indent=2), encoding="utf-8")
        reg = _register_artifact(str(story_path), filename=f"{abase}_storyboard.json", mime="application/json", project_id=project_id)
        if reg.get("ok"):
            art["storyboard"] = {k: reg.get(k) for k in ("artifact_id", "filename", "size_bytes", "sha256", "download_url", "playback_url")}
    final_path = Path(str(res.get("path") or ""))
    sheet_path = ARTIFACT_ROOT / f"{p['id']}_contact_sheet.jpg"
    if not art.get("contact_sheet") and final_path.is_file():
        try:
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(final_path),
                 "-vf", "select='eq(n,0)+eq(n,120)+eq(n,240)+eq(n,360)+eq(n,480)',scale=480:-1,tile=3x2",
                 "-frames:v", "1", str(sheet_path)],
                capture_output=True, text=True, timeout=60,
            )
            if sheet_path.is_file():
                reg = _register_artifact(str(sheet_path), filename=f"{abase}_contact_sheet.jpg", mime="image/jpeg", project_id=project_id)
                if reg.get("ok"):
                    art["contact_sheet"] = {k: reg.get(k) for k in ("artifact_id", "filename", "size_bytes", "sha256", "download_url", "playback_url")}
        except Exception:
            pass
    zip_path = ARTIFACT_ROOT / f"{p['id']}_source_package.zip"
    if not art.get("source_package") and final_path.is_file():
        try:
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for name, path in (("script.json", script_path), ("storyboard.json", story_path), ("qa_report.json", qa_path)):
                    if path.is_file():
                        zf.write(path, name)
                for name, key in (("manifest.json", "manifest_path"), ("editable_project.json", "project_path"), ("subtitles.srt", "srt_path")):
                    fp = Path(str(res.get(key) or ""))
                    if fp.is_file():
                        zf.write(fp, name)
                es_art = art.get("srt_es") if isinstance(art.get("srt_es"), dict) else {}
                es_path = ARTIFACT_ROOT / f"{p['id']}_subtitles_es.srt"
                if es_path.is_file():
                    zf.write(es_path, "subtitles_es.srt")
            reg = _register_artifact(str(zip_path), filename=f"{abase}_source_package.zip", mime="application/zip", project_id=project_id)
            if reg.get("ok"):
                art["source_package"] = {k: reg.get(k) for k in ("artifact_id", "filename", "size_bytes", "sha256", "download_url", "playback_url")}
        except Exception:
            pass
    state["artifacts"] = art
    state.setdefault("stages", {})["EXPORT"] = {"status": "done", "at": _now(), "artifacts": {k: v.get("artifact_id") for k, v in art.items() if isinstance(v, dict)}}
    _update(p["id"], state=state, progress=97)


def _run_stage_review(p: dict[str, Any]) -> None:
    state = p.get("state") or {}
    state.setdefault("stages", {})["PRIVATE_REVIEW"] = {"status": "done", "at": _now(), "publication": "not_published"}
    _update(p["id"], status="private_review", stage="PRIVATE_REVIEW", progress=100, result={"artifacts": state.get("artifacts"), "qa_report": state.get("qa_report"), "edit_job_id": state.get("edit_job_id"), "narration_job_id": state.get("narration_job_id")}, state=state)
    _event(p["id"], "private_review_ready", stage="PRIVATE_REVIEW", data={"published": False})


def process_production(pid: str) -> None:
    p = _get(pid)
    if not p or p["status"] not in ACTIVE_STATUSES:
        return
    try:
        for stage_name, fn in (
            ("VALIDATING", _run_stage_validate), ("PLANNING", _run_stage_planning), ("NARRATION", _run_stage_narration),
            ("VISUALS", _run_stage_visuals), ("ASSEMBLY", _run_stage_assembly), ("QUALITY_CHECK", _run_stage_qa),
            ("EXPORT", _run_stage_export), ("PRIVATE_REVIEW", _run_stage_review),
        ):
            p = _get(pid)
            if not p or p["status"] == "cancelled":
                return
            if p["status"] == "paused":
                return
            state = p.get("state") or {}
            if (state.get("stages") or {}).get(stage_name, {}).get("status") == "done":
                continue
            fn(p)
        p = _get(pid)
        if p and p["status"] not in {"private_review", "cancelled"}:
            _run_stage_review(p)
    except Exception as exc:
        p = _get(pid)
        if p and p["status"] == "cancelled":
            return
        if str(exc) == "production_paused":
            return
        _update(pid, status="failed", error=f"{type(exc).__name__}: {str(exc)[:900]}")
        _event(pid, "failed", stage=(p or {}).get("stage", ""), data={"error": str(exc)[:900]})


TRANSIENT_RECOVERY_MARKERS = (
    "connecterror",
    "connection refused",
    "el studio se reinició",
    "interrumpido",
    "remotedisconnected",
    "job_failed:failed",
)


def recover_interrupted_productions() -> list[str]:
    """Re-queue productions that failed only because a host/service restarted.

    Called once when the worker boots (after Studio is reachable).  A power
    loss/reboot can leave a production failed with ConnectError, a Studio
    'interrumpido' job or a RemoteDisconnected.  Those are not content
    failures: the durable state still has every valid clip, so we set the
    production back to queued and let _run_stage_visuals adopt/resume it.
    Real failures (black clips exhausted, validation errors, cancellations)
    are left untouched.
    """
    init_db()
    recovered: list[str] = []
    with _connect() as conn:
        rows = conn.execute("SELECT id, error FROM productions WHERE status='failed'").fetchall()
    for r in rows:
        err = str(r["error"] or "").lower()
        if any(marker in err for marker in TRANSIENT_RECOVERY_MARKERS):
            _update(r["id"], status="queued", error=None)
            _event(r["id"], "auto_recovery_after_reboot", stage="VISUALS", data={"previous_error": str(r["error"])[:300]})
            recovered.append(r["id"])
    return recovered


def run_worker() -> None:
    init_db()
    # Wait for the local Studio API to be ready after a host reboot before
    # touching any production.  Without this the first submit can race
    # uvicorn startup and fail with Connection refused.
    for _ in range(90):
        health = _studio("GET", "/health", timeout=5)
        if health.get("ok") or str(health.get("status", "")).lower() in {"ok", "healthy"}:
            break
        time.sleep(2)
    try:
        recover_interrupted_productions()
    except Exception:
        pass
    while True:
        try:
            with _connect() as conn:
                rows = conn.execute("SELECT id FROM productions WHERE status IN ('queued','validating','planning','narration','visuals','assembly','quality_check','export') ORDER BY created_at ASC LIMIT 1").fetchall()
            if rows:
                process_production(rows[0]["id"])
            else:
                time.sleep(POLL_SEC)
        except Exception:
            time.sleep(POLL_SEC)


def review_production(pid: str) -> dict[str, Any]:
    return production_status(pid)


def export_production(pid: str) -> dict[str, Any]:
    p = _get(pid)
    if not p:
        return {"ok": False, "error": "production_not_found"}
    result = p.get("result") or {}
    return {"ok": bool(result.get("artifacts")), "production_id": pid, "status": p["status"], "artifacts": result.get("artifacts"), "qa_report": result.get("qa_report")}
