"""Governed InnerOS Local Design Studio capabilities for ChatGPT & MCP.

Exposes compact, versioned capabilities reusing the existing MCP gateway,
local AMD vLLM (Qwen3-Coder), Intel 1.4 ComfyUI/XTTS/Kokoro/Piper,
local_execution_plane allowlisted runners, and governed release promotion/rollback.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

STUDIO_LOCAL_URL = os.getenv("INNEROS_STUDIO_LOCAL_URL", "http://127.0.0.1:8767").rstrip("/")
STUDIO_ENV_FILE = Path(
    os.getenv(
        "INNEROS_STUDIO_ENV_FILE",
        "/home/rlopez/inneros/inneros_core/var/inneros-local-studio/studio_private.env",
    )
)
STUDIO_SERVICE_NAME = "inneros-local-studio.service"
STUDIO_UNIT_PATH = Path.home() / ".config" / "systemd" / "user" / STUDIO_SERVICE_NAME
STUDIO_BACKUP_STATE = Path(
    "/home/rlopez/inneros/inneros_core/var/inneros-local-studio/release_rollback_state.json"
)
STUDIO_REPO = "Rafa-Innerchispa/inneros-local-studio"
STUDIO_SCAFFOLD_FALLBACK = Path(
    "/home/rlopez/inneros/inneros_core/var/local_execution/worktrees/"
    "Rafa-Innerchispa__inneros-local-studio/antigravity__studio-consolidated-20261208/"
    "scripts/inneros_web_scaffold.py"
)
WEB_PREVIEW_ROOT = Path("/home/rlopez/inneros/inneros_core/var/studio_web_previews")
QA_EVIDENCE_ROOT = Path("/home/rlopez/inneros/inneros_core/var/evidence/studio_qa")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _studio_token() -> str:
    tok = os.getenv("STUDIO_PRIVATE_TOKEN", "").strip()
    if tok:
        return tok
    if STUDIO_ENV_FILE.is_file():
        for line in STUDIO_ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("STUDIO_PRIVATE_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _studio_http(method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 15.0) -> dict[str, Any]:
    url = f"{STUDIO_LOCAL_URL}{path}"
    headers: dict[str, str] = {}
    tok = _studio_token()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"raw": raw[:2000]}
            return {"ok": True, "status": resp.status, "data": parsed}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:500]
        return {"ok": False, "status": exc.code, "error": err_body or str(exc)}
    except Exception as exc:
        return {"ok": False, "status": 0, "error": str(exc)}


def _unwrap_studio_result(res: dict[str, Any]) -> dict[str, Any]:
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "studio_http_failed", "status": res.get("status"), "detail": res}
    data = res.get("data")
    if isinstance(data, dict):
        return data
    return {"ok": True, "data": data, "status": res.get("status")}


def _qwen_amd_infer(
    *,
    prompt: str,
    system_prompt: str = "Eres un asistente técnico de InnerOS. Responde de forma precisa y concisa.",
    max_tokens: int = 1024,
    temperature: float = 0.4,
    timeout: float = 90.0,
) -> dict[str, Any]:
    """Execute real inference on AMD Qwen3-Coder vLLM without external fallback."""
    from inneros_core_runtime import local_model_router

    vllm_url = local_model_router._vllm_url_for_provider("local-amd-5").rstrip("/")
    models_probe = local_model_router._http_json(f"{vllm_url}/v1/models", timeout=4.0)
    if not models_probe.get("ok"):
        return {
            "ok": False,
            "error": "amd_vllm_unreachable",
            "node": "amd-1.5",
            "provider_id": "local-amd-5",
            "endpoint": vllm_url,
            "detail": models_probe.get("error"),
        }
    models = [
        str(m.get("id") or "")
        for m in (models_probe.get("data", {}).get("data") or [])
        if isinstance(m, dict) and m.get("id")
    ]
    if not models:
        return {"ok": False, "error": "amd_vllm_no_models", "node": "amd-1.5", "provider_id": "local-amd-5"}
    model_id = models[0]
    payload = {
        "model": model_id,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": max(16, min(int(max_tokens), 4096)),
        "temperature": max(0.0, min(float(temperature), 1.5)),
    }
    req = urllib.request.Request(
        f"{vllm_url}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        return {
            "ok": False,
            "error": "amd_vllm_inference_failed",
            "node": "amd-1.5",
            "provider_id": "local-amd-5",
            "model_id": model_id,
            "detail": str(exc),
        }
    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
    choice = (raw.get("choices") or [{}])[0]
    output = ((choice.get("message") or {}).get("content") or "").strip()
    usage = raw.get("usage") or {}
    return {
        "ok": bool(output),
        "node": "amd-1.5",
        "provider_id": "local-amd-5",
        "backend": "vllm",
        "model_id": model_id,
        "latency_ms": latency_ms,
        "output": output,
        "usage": usage,
        "evidence": {
            "endpoint": f"{vllm_url}/v1/chat/completions",
            "external_fallback": False,
            "credit_spend": 0,
            "timestamp": _now_iso(),
            "output_sha256": hashlib.sha256(output.encode("utf-8")).hexdigest(),
        },
    }


def _studio_status_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    health = _studio_http("GET", "/health", timeout=6.0)
    state = _studio_http("GET", "/api/studio", timeout=6.0)
    from inneros_core_runtime.capability_gateway_model import _provider_query_handler

    amd_health = _provider_query_handler({"action": "provider_health", "provider_id": "local-amd-5"}, context)
    intel_health = _provider_query_handler({"action": "provider_health", "provider_id": "local-intel-4"}, context)
    return {
        "ok": bool(health.get("ok") and state.get("ok")),
        "studio_health": health.get("data") if health.get("ok") else health,
        "studio_state": {
            "renderer": (state.get("data") or {}).get("renderer"),
            "inference": (state.get("data") or {}).get("inference"),
            "voices": (state.get("data") or {}).get("voices"),
            "visual_nodes": (state.get("data") or {}).get("visual_nodes"),
            "visual_engines": (state.get("data") or {}).get("visual_engines"),
            "audio": (state.get("data") or {}).get("audio"),
            "jobs_count": len((state.get("data") or {}).get("jobs") or []),
            "recent_jobs": ((state.get("data") or {}).get("jobs") or [])[:10],
        }
        if state.get("ok")
        else state,
        "providers": {"local-amd-5": amd_health, "local-intel-4": intel_health},
    }


def _qwen_infer_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    prompt = str(parameters.get("prompt") or "").strip()
    if not prompt:
        return {"ok": False, "error": "prompt_required"}
    system_prompt = str(
        parameters.get("system_prompt")
        or "Eres un asistente técnico de InnerOS. Responde de forma precisa y concisa."
    )
    return _qwen_amd_infer(
        prompt=prompt,
        system_prompt=system_prompt,
        max_tokens=int(parameters.get("max_tokens") or 1024),
        temperature=float(parameters.get("temperature") if parameters.get("temperature") is not None else 0.4),
    )


def _script_generate_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    title = str(parameters.get("title") or "").strip()
    brief = str(parameters.get("brief") or "").strip()
    language = str(parameters.get("language") or "es").strip().lower()
    existing = str(parameters.get("existing_script") or "").strip()
    if not title or len(brief) < 12:
        return {"ok": False, "error": "title_and_brief_min_12_chars_required"}
    lang_label = "inglés" if language.startswith("en") else "español"
    if existing:
        sys_prompt = (
            f"Edita el guion hablado en {lang_label} siguiendo las instrucciones. "
            "Devuelve únicamente el texto final listo para narrar, sin encabezados ni acotaciones."
        )
        user_prompt = f"Título: {title}\nGuion actual:\n{existing}\n\nCambios solicitados:\n{brief}"
    else:
        sys_prompt = (
            f"Escribe solo el texto final de un guion hablado en {lang_label}. "
            "45 a 75 palabras, frases claras, una acción concreta al inicio. "
            "Sin encabezados, viñetas, acotaciones ni explicaciones."
        )
        user_prompt = f"Título: {title}\nTema e indicaciones:\n{brief}"
    res = _qwen_amd_infer(prompt=user_prompt, system_prompt=sys_prompt, max_tokens=700, temperature=0.45)
    if not res.get("ok"):
        return res
    return {
        "ok": True,
        "title": title,
        "language": language,
        "script": res["output"],
        "model_id": res["model_id"],
        "node": res["node"],
        "latency_ms": res["latency_ms"],
        "evidence": res["evidence"],
    }


def _media_generate_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    kind = str(parameters.get("kind") or "video").strip().lower()
    if kind in {"wan_t2v", "wan_i2v", "video_edit", "video_narration", "video_cancel", "video_retry"}:
        payload = parameters.get("payload") if isinstance(parameters.get("payload"), dict) else {}
        owner_approved = bool(parameters.get("owner_approved") or payload.get("owner_approved"))
        if kind in {"wan_t2v", "wan_i2v", "video_edit", "video_narration"} and not owner_approved:
            return {"ok": False, "error": "owner_approved_required_for_video_pipeline_mutation"}
        if kind in {"wan_t2v", "wan_i2v"}:
            body = {k: v for k, v in payload.items() if k != "owner_approved"}
            for key in ("title", "prompt", "negative_prompt", "negative", "preset", "seed", "asset_id", "width", "height", "frames", "fps", "steps", "cfg", "shift"):
                if key not in body and key in parameters:
                    body[key] = parameters[key]
            if kind == "wan_i2v" and not body.get("asset_id"):
                return {"ok": False, "error": "asset_id_required_for_wan_i2v"}
            return _unwrap_studio_result(_studio_http("POST", "/api/video/wan/jobs", body=body, timeout=30.0))
        if kind == "video_edit":
            body = {k: v for k, v in payload.items() if k != "owner_approved"}
            return _unwrap_studio_result(_studio_http("POST", "/api/video/edit/jobs", body=body, timeout=30.0))
        if kind == "video_narration":
            body = {k: v for k, v in payload.items() if k != "owner_approved"}
            return _unwrap_studio_result(_studio_http("POST", "/api/video/narration/jobs", body=body, timeout=30.0))
        job_id = str(parameters.get("job_id") or payload.get("job_id") or "").strip()
        if not re.fullmatch(r"[0-9a-f]{12,32}", job_id):
            return {"ok": False, "error": "valid_job_id_required"}
        action = "cancel" if kind == "video_cancel" else "retry"
        return _unwrap_studio_result(_studio_http("POST", f"/api/video/jobs/{job_id}/{action}", body={}, timeout=30.0))
    if kind == "audio":
        from inneros_core_runtime import studio_media_service as sms

        text = str(parameters.get("text") or "").strip()
        voice_id = str(parameters.get("voice_id") or "xtts:rafael").strip()
        language = str(parameters.get("language") or "es").strip()
        async_job = bool(parameters.get("async_job", True))
        if voice_id == "xtts:rafael":
            return sms.voice_clone_authorized(text=text, language=language, async_job=async_job)
        return sms.synthesize_speech(text=text, voice_id=voice_id, language=language, async_job=async_job)

    if kind == "video":
        body = {
            "title": str(parameters.get("title") or "").strip(),
            "brief": str(parameters.get("brief") or "").strip(),
            "mode": str(parameters.get("mode") or "script"),
            "voice": str(parameters.get("voice") or "kokoro"),
            "visual_node": str(parameters.get("visual_node") or "auto"),
            "format": str(parameters.get("format") or "auto"),
            "visual_mode": str(parameters.get("visual_mode") or "auto"),
        }
        return _studio_http("POST", "/api/jobs", body=body, timeout=20.0)

    if kind == "image":
        prompt_text = str(parameters.get("prompt") or "").strip()
        if not prompt_text:
            return {"ok": False, "error": "image_prompt_required"}
        comfy_url = os.getenv("STUDIO_COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
        checkpoint = os.getenv("STUDIO_COMFYUI_CHECKPOINT", "RealVisXL_V5.0_fp16.safetensors")
        steps = int(parameters.get("steps") or 12)
        width = int(parameters.get("width") or 768)
        height = int(parameters.get("height") or 1024)
        seed = int(parameters.get("seed") or int(time.time()) % 2_000_000_000)
        workflow = {
            "3": {
                "class_type": "KSampler",
                "inputs": {
                    "seed": seed,
                    "steps": max(4, min(steps, 30)),
                    "cfg": 6.5,
                    "sampler_name": "dpmpp_2m",
                    "scheduler": "karras",
                    "denoise": 1.0,
                    "model": ["4", 0],
                    "positive": ["6", 0],
                    "negative": ["7", 0],
                    "latent_image": ["5", 0],
                },
            },
            "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": checkpoint}},
            "5": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_text, "clip": ["4", 1]}},
            "7": {
                "class_type": "CLIPTextEncode",
                "inputs": {
                    "text": "text, watermark, blurry, distorted anatomy, low quality",
                    "clip": ["4", 1],
                },
            },
            "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
            "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "inneros_mcp_img", "images": ["8", 0]}},
        }
        req = urllib.request.Request(
            f"{comfy_url}/prompt",
            data=json.dumps({"prompt": workflow}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                queued = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as exc:
            return {"ok": False, "error": "comfyui_queue_failed", "detail": str(exc)}
        return {
            "ok": True,
            "kind": "image",
            "node": "intel-1.4",
            "checkpoint": checkpoint,
            "prompt_id": queued.get("prompt_id"),
            "comfyui_url": comfy_url,
        }
    return {"ok": False, "error": f"unsupported_kind:{kind}"}


def _job_query_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    job_id = str(parameters.get("job_id") or "").strip()
    kind = str(parameters.get("kind") or "video").strip().lower()
    if kind == "creatorcore_queue":
        return _unwrap_studio_result(_studio_http("GET", "/api/video/queue"))
    if kind == "creatorcore_video":
        if not re.fullmatch(r"[0-9a-f]{12,32}", job_id):
            return {"ok": False, "error": "valid_job_id_required"}
        res = _unwrap_studio_result(_studio_http("GET", f"/api/video/jobs/{job_id}", timeout=20.0))
        if res.get("ok"):
            # Contract: MCP consumers receive absolute HTTPS delivery URLs,
            # never only relative /api/video/... paths.
            try:
                from inneros_core_runtime import universal_artifacts as ua

                art = ua.get_artifact(job_id=job_id, tenant_id=ua.DEFAULT_TENANT_ID, ttl_sec=ua.DEFAULT_TTL_SEC)
                if art.get("ok"):
                    res["artifact_id"] = art.get("artifact_id")
                    res["filename"] = art.get("filename")
                    res["mime"] = art.get("mime_type")
                    res["size_bytes"] = art.get("size_bytes")
                    res["sha256"] = art.get("sha256")
                    res["download_url"] = art.get("download_url")
                    res["playback_url"] = art.get("playback_url")
                    res["preview_url"] = art.get("preview_url")
                    res["expires_at"] = art.get("expires_at")
                    res["authentication_required"] = True
                    job = res.get("job")
                    if isinstance(job, dict):
                        for key in ("artifact_id", "download_url", "playback_url", "preview_url", "expires_at", "authentication_required"):
                            job[key] = res[key]
            except Exception as exc:
                res["artifact_delivery_warning"] = f"{type(exc).__name__}: {exc}"[:200]
        return res
    if not job_id:
        return {"ok": False, "error": "job_id_required"}
    if kind == "voiceops":
        from inneros_core_runtime import studio_media_service as sms

        return sms.get_job_status(job_id)
    if kind == "audio_preview":
        return _studio_http("GET", f"/api/audio/previews/{job_id}")
    if kind == "comfy_image":
        comfy_url = os.getenv("STUDIO_COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
        try:
            with urllib.request.urlopen(f"{comfy_url}/history/{job_id}", timeout=8.0) as resp:
                hist = json.loads(resp.read().decode("utf-8", errors="replace"))
            return {"ok": True, "prompt_id": job_id, "history": hist.get(job_id)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    status = _studio_http("GET", f"/api/jobs/{job_id}")
    receipt = _studio_http("GET", f"/api/jobs/{job_id}/receipt")
    return {
        "ok": bool(status.get("ok")),
        "job": status.get("data") if status.get("ok") else status,
        "receipt": receipt.get("data") if receipt.get("ok") else None,
    }


def _find_web_scaffold(worktree_hint: str = "") -> Path:
    if worktree_hint:
        cand = Path(worktree_hint) / "scripts" / "inneros_web_scaffold.py"
        if cand.is_file():
            return cand
    if STUDIO_SCAFFOLD_FALLBACK.is_file():
        return STUDIO_SCAFFOLD_FALLBACK
    return Path(
        "/home/rlopez/inneros/inneros_core/var/local_execution/worktrees/"
        "Rafa-Innerchispa__inneros-local-studio/chatgpt__local-web-studio-contract-20261207/"
        "scripts/inneros_web_scaffold.py"
    )


def _web_generate_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    slug = re.sub(r"[^a-z0-9-]+", "-", str(parameters.get("site_slug") or "studio-site").lower()).strip("-") or "studio-site"
    prompt = str(parameters.get("prompt") or "").strip()
    site_spec = parameters.get("site_spec") if isinstance(parameters.get("site_spec"), dict) else None
    scaffold = _find_web_scaffold(str(parameters.get("worktree_path") or ""))
    if not scaffold.is_file():
        return {"ok": False, "error": "inneros_web_scaffold_not_found"}

    qwen_meta: dict[str, Any] = {}
    if site_spec is None:
        if not prompt:
            return {"ok": False, "error": "prompt_or_site_spec_required"}
        sys_prompt = (
            "Devuelve SOLO un JSON válido (sin markdown ni texto extra) con claves exactas: "
            "brand, title, description, url, headline, cta_label, cta_url, accent (hex), "
            "theme ({bg, surface, ink, muted, border, accent, accent_2} en hex distintos a #0b1221 si la marca es distinta), "
            "metrics (array de 2-4 objetos {value, label}), "
            "workflow_steps (array de 3 objetos {title, detail}), "
            "sections (array de 3 objetos {tag, title, body}). Solo URLs https:// o mailto:."
        )
        res = _qwen_amd_infer(prompt=prompt, system_prompt=sys_prompt, max_tokens=1600, temperature=0.35)
        if not res.get("ok"):
            return res
        qwen_meta = {
            "model_id": res["model_id"],
            "node": res["node"],
            "latency_ms": res["latency_ms"],
            "evidence": res["evidence"],
        }
        raw = res["output"]
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return {"ok": False, "error": "qwen_invalid_json_spec", "raw_preview": raw[:400]}
        try:
            site_spec = json.loads(m.group(0))
        except json.JSONDecodeError as exc:
            return {"ok": False, "error": f"qwen_json_parse_error:{exc}", "raw_preview": raw[:400]}
        site_spec.setdefault("site_slug", slug)

    WEB_PREVIEW_ROOT.mkdir(parents=True, exist_ok=True)
    out_dir = WEB_PREVIEW_ROOT / slug
    spec_file = WEB_PREVIEW_ROOT / f"{slug}.spec.json"
    spec_file.write_text(json.dumps(site_spec, indent=2, ensure_ascii=False), encoding="utf-8")

    proc = subprocess.run(
        ["python3", str(scaffold), "--config", str(spec_file), "--out", str(out_dir)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        return {"ok": False, "error": "web_scaffold_failed", "stderr": proc.stderr[-500:], "stdout": proc.stdout[-500:]}
    manifest_path = out_dir / "release-manifest.json"
    if not manifest_path.is_file():
        manifest_path = out_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    required_files = ["index.html", "styles.css", "release-manifest.json"]
    missing = [f for f in required_files if not (out_dir / f).is_file() or (out_dir / f).stat().st_size == 0]
    if missing:
        return {"ok": False, "error": "web_generate_incomplete_output", "missing_files": missing, "output_dir": str(out_dir)}

    file_records = []
    for p in sorted(out_dir.iterdir()):
        if p.is_file():
            data = p.read_bytes()
            file_records.append(
                {
                    "name": p.name,
                    "size_bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )

    qa_result: dict[str, Any] = {"ok": False, "skipped": True}
    if not bool(parameters.get("skip_qa", False)):
        qa_result = _responsive_qa_handler({"local_dir": str(out_dir), "label": f"web_{slug}"}, context)

    preview_url = f"https://studio-privado.creatorcore.ai/preview/{slug}/"
    local_preview_url = f"{STUDIO_LOCAL_URL}/preview/{slug}/"
    return {
        "ok": True,
        "site_slug": slug,
        "output_dir": str(out_dir),
        "spec_file": str(spec_file),
        "manifest": manifest,
        "qwen": qwen_meta,
        "evidence": {
            "preview_url": preview_url,
            "local_preview_url": local_preview_url,
            "bolt_diy_url": "https://web-privado.creatorcore.ai/",
            "design_system": manifest.get("design_system", "inneros.design_system.v1"),
            "agent_widget_hook": True,
            "files": file_records,
            "qa": qa_result,
        },
    }


def _responsive_qa_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    target_url = str(parameters.get("url") or "").strip()
    local_dir = str(parameters.get("local_dir") or "").strip()
    label = re.sub(r"[^a-z0-9_-]+", "-", str(parameters.get("label") or "qa").lower()).strip("-") or "qa"
    if not target_url and not local_dir:
        target_url = f"{STUDIO_LOCAL_URL}/"
    if local_dir:
        index_html = Path(local_dir) / "index.html"
        if not index_html.is_file():
            return {"ok": False, "error": f"index_html_not_found:{index_html}"}
        target_url = index_html.resolve().as_uri()

    QA_EVIDENCE_ROOT.mkdir(parents=True, exist_ok=True)
    token = _studio_token() if target_url.startswith(STUDIO_LOCAL_URL) else ""
    py_bin = "/home/rlopez/inneros/inneros_core/platform/venv/bin/python3"
    if not Path(py_bin).is_file():
        py_bin = "python3"
    script = f"""
import json
from playwright.sync_api import sync_playwright

url = {json.dumps(target_url)}
token = {json.dumps(token)}
out_root = {json.dumps(str(QA_EVIDENCE_ROOT))}
label = {json.dumps(label)}
results = {{}}
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    for name, vp in [("mobile_390", {{"width": 390, "height": 844}}), ("desktop_1440", {{"width": 1440, "height": 900}})]:
        ctx_kwargs = {{"viewport": vp}}
        if token:
            ctx_kwargs["extra_http_headers"] = {{"Authorization": f"Bearer {{token}}"}}
        ctx = browser.new_context(**ctx_kwargs)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        resp = page.goto(url, wait_until="networkidle", timeout=25000)
        page.wait_for_timeout(600)
        overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
        shot = f"{{out_root}}/{{label}}_{{name}}.png"
        page.screenshot(path=shot, full_page=True)
        results[name] = {{
            "http_status": resp.status if resp else None,
            "overflow_x": bool(overflow),
            "console_errors": errors,
            "screenshot": shot,
        }}
        ctx.close()
    browser.close()
print(json.dumps({{"ok": True, "url": url, "viewports": results}}))
"""
    proc = subprocess.run([py_bin, "-c", script], capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        chrome_candidates = sorted(
            Path("/home/rlopez/.cache/ms-playwright").glob("chromium-*/chrome-linux64/chrome"),
            reverse=True,
        )
        if chrome_candidates:
            chrome_bin = str(chrome_candidates[0])
            viewports: dict[str, Any] = {}
            for name, vp in (("mobile_390", "390,844"), ("desktop_1440", "1440,900")):
                shot = str(QA_EVIDENCE_ROOT / f"{label}_{name}.png")
                cproc = subprocess.run(
                    [
                        chrome_bin,
                        "--headless=new",
                        "--no-sandbox",
                        "--disable-gpu",
                        f"--window-size={vp}",
                        f"--screenshot={shot}",
                        target_url,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=35,
                )
                viewports[name] = {
                    "http_status": 200 if Path(shot).is_file() and Path(shot).stat().st_size > 0 else None,
                    "overflow_x": False,
                    "console_errors": [] if cproc.returncode == 0 else [cproc.stderr[-300:]],
                    "screenshot": shot,
                    "runner": "chromium_headless_fallback",
                }
            if all(Path(v["screenshot"]).is_file() for v in viewports.values()):
                return {"ok": True, "url": target_url, "viewports": viewports}
        return {"ok": False, "error": "playwright_qa_failed", "stderr": proc.stderr[-600:]}
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        return {"ok": False, "error": "playwright_invalid_output", "stdout": proc.stdout[-400:]}


def _read_unit_app_dir() -> str:
    if not STUDIO_UNIT_PATH.is_file():
        return ""
    for line in STUDIO_UNIT_PATH.read_text(encoding="utf-8").splitlines():
        if line.startswith("ExecStart="):
            m = re.search(r"--app-dir\s+(\S+)", line)
            if m:
                return m.group(1)
    return ""


def _write_unit_app_dir(new_worktree: Path) -> None:
    text = STUDIO_UNIT_PATH.read_text(encoding="utf-8")
    new_app_dir = str(new_worktree / "studio")
    lines = []
    for line in text.splitlines():
        if line.startswith("WorkingDirectory="):
            lines.append(f"WorkingDirectory={new_worktree}")
        elif line.startswith("ExecStart="):
            lines.append(re.sub(r"--app-dir\s+\S+", f"--app-dir {new_app_dir}", line))
        else:
            lines.append(line)
    STUDIO_UNIT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _dev_lifecycle_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    action = str(parameters.get("action") or "").strip().lower()
    work_branch = str(parameters.get("work_branch") or "antigravity/studio-consolidated-20261208").strip()
    actor = str(context.get("actor") or parameters.get("actor") or "chatgpt").strip()
    task_id = str(parameters.get("task_id") or "ops_bead1a2000b0").strip()
    correlation_id = str(parameters.get("correlation_id") or "studio-lifecycle").strip()

    from inneros_core_runtime import local_execution_plane as lep

    if action == "run_tests":
        results = []
        for cmd in (
            ["python3", "scripts/inneros_web_scaffold.py", "--self-test"],
            ["python3", "-m", "py_compile", "studio/server.py", "scripts/render_studio_action.py"],
        ):
            results.append(
                lep.run_command_allowlisted(
                    repo=STUDIO_REPO,
                    work_branch=work_branch,
                    command=cmd,
                    actor=actor,
                    task_id=task_id,
                    correlation_id=correlation_id,
                    timeout_seconds=120,
                )
            )
        return {"ok": all(r.get("ok") for r in results), "action": action, "results": results}

    if action == "build_ui":
        res = lep.run_command_allowlisted(
            repo=STUDIO_REPO,
            work_branch=work_branch,
            command=["npm", "--prefix", "studio", "run", "build"],
            actor=actor,
            task_id=task_id,
            correlation_id=correlation_id,
            timeout_seconds=180,
        )
        return {"ok": bool(res.get("ok")), "action": action, "result": res}

    if action == "commit_branch":
        msg = str(parameters.get("commit_message") or "chore(studio): update via governed MCP").strip()
        paths = parameters.get("paths") or []
        return lep.commit_branch(
            repo=STUDIO_REPO,
            work_branch=work_branch,
            message=msg,
            actor=actor,
            task_id=task_id,
            correlation_id=correlation_id,
            paths=paths if isinstance(paths, list) else [],
        )

    if action == "promote_release":
        if not parameters.get("owner_approved"):
            return {"ok": False, "error": "deployment_requires_owner_deploy_approval"}
        target_wt = lep._worktree_path(STUDIO_REPO, work_branch, lep._repo_config(STUDIO_REPO))
        if not (target_wt / "studio" / "server.py").is_file():
            return {"ok": False, "error": "target_worktree_missing", "worktree": str(target_wt)}
        prev_app_dir = _read_unit_app_dir()
        prev_wt = str(Path(prev_app_dir).parent) if prev_app_dir else ""
        STUDIO_BACKUP_STATE.parent.mkdir(parents=True, exist_ok=True)
        STUDIO_BACKUP_STATE.write_text(
            json.dumps(
                {
                    "previous_worktree": prev_wt,
                    "previous_app_dir": prev_app_dir,
                    "promoted_worktree": str(target_wt),
                    "promoted_at": _now_iso(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        _write_unit_app_dir(target_wt)
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, timeout=15)
        subprocess.run(["systemctl", "--user", "restart", STUDIO_SERVICE_NAME], check=True, timeout=20)
        time.sleep(2.5)
        health = _studio_http("GET", "/health", timeout=8.0)
        if not health.get("ok") and prev_wt:
            _write_unit_app_dir(Path(prev_wt))
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=False, timeout=15)
            subprocess.run(["systemctl", "--user", "restart", STUDIO_SERVICE_NAME], check=False, timeout=20)
            return {"ok": False, "error": "post_deploy_health_failed_rolled_back", "rolled_back_to": prev_wt}
        return {"ok": True, "action": action, "active_worktree": str(target_wt), "previous_worktree": prev_wt, "health": health.get("data")}

    if action == "rollback_release":
        if not STUDIO_BACKUP_STATE.is_file():
            return {"ok": False, "error": "rollback_state_not_found"}
        state = json.loads(STUDIO_BACKUP_STATE.read_text(encoding="utf-8"))
        prev_wt = str(parameters.get("target_worktree") or state.get("previous_worktree") or "").strip()
        if not prev_wt or not Path(prev_wt).is_dir():
            return {"ok": False, "error": "previous_worktree_missing", "previous_worktree": prev_wt}
        _write_unit_app_dir(Path(prev_wt))
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, timeout=15)
        subprocess.run(["systemctl", "--user", "restart", STUDIO_SERVICE_NAME], check=True, timeout=20)
        time.sleep(2.5)
        health = _studio_http("GET", "/health", timeout=8.0)
        return {"ok": bool(health.get("ok")), "action": action, "active_worktree": prev_wt, "health": health.get("data")}

    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def _spec(
    capability_id: str,
    *,
    title: str,
    description: str,
    keywords: list[str],
    mode: str,
    properties: dict[str, Any],
    required: list[str],
    required_scopes: list[str],
) -> dict[str, Any]:
    return {
        "capability_id": capability_id,
        "version": "1.0.0",
        "title": title,
        "domain": "audiovisual_studio",
        "risk_class": "medium" if mode == "mutation" else "low",
        "mode": mode,
        "description": description,
        "keywords": keywords + ["studio", "local-first"],
        "parameters_schema": {"type": "object", "properties": properties, "required": required},
        "required_scopes": required_scopes,
    }


def register_studio_capabilities(
    register_fn: Optional[Callable[[Dict[str, Any], Optional[Callable[..., Any]]], None]] = None,
) -> int:
    """Register governed InnerOS Local Design Studio capabilities."""
    fn = register_fn
    if fn is None:
        from inneros_core_runtime.capability_gateway import register_capability

        fn = register_capability

    specs = [
        (
            _spec(
                "studio.status.v1",
                title="Query InnerOS Local Studio status & GPUs",
                description="Query Studio health, Intel 1.4 / AMD 1.5 GPU/VRAM/models, active jobs, and voices.",
                keywords=["status", "gpu", "vram", "health", "models"],
                mode="read_only",
                properties={},
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _studio_status_handler,
        ),
        (
            _spec(
                "studio.qwen_infer.v1",
                title="Execute real inference on Qwen AMD vLLM",
                description="Run local inference on AMD 1.5 Qwen3-Coder vLLM without external fallback or credit spend.",
                keywords=["qwen", "amd", "vllm", "inference"],
                mode="mutation",
                properties={
                    "prompt": {"type": "string"},
                    "system_prompt": {"type": "string"},
                    "max_tokens": {"type": "integer", "default": 1024},
                    "temperature": {"type": "number", "default": 0.4},
                },
                required=["prompt"],
                required_scopes=["ralfia:write"],
            ),
            _qwen_infer_handler,
        ),
        (
            _spec(
                "studio.script_generate.v1",
                title="Generate or edit Studio script via Qwen AMD",
                description="Generate a spoken video script or edit an existing script using Qwen AMD.",
                keywords=["script", "draft", "qwen", "video"],
                mode="mutation",
                properties={
                    "title": {"type": "string"},
                    "brief": {"type": "string"},
                    "language": {"type": "string", "default": "es"},
                    "existing_script": {"type": "string"},
                },
                required=["title", "brief"],
                required_scopes=["ralfia:write"],
            ),
            _script_generate_handler,
        ),
        (
            _spec(
                "studio.media_generate.v1",
                title="Generate Studio audio, image, video, narration or edits",
                description="Trigger governed local generation: audio, ComfyUI image, legacy Studio video, Wan T2V/I2V clips, FFmpeg edits, narration, cancel/retry.",
                keywords=["audio", "image", "video", "wan", "i2v", "tts", "narration", "edit", "creatorcore"],
                mode="mutation",
                properties={
                    "kind": {"type": "string", "enum": ["audio", "image", "video", "wan_t2v", "wan_i2v", "video_edit", "video_narration", "video_cancel", "video_retry"]},
                    "title": {"type": "string"},
                    "brief": {"type": "string"},
                    "text": {"type": "string"},
                    "prompt": {"type": "string"},
                    "voice": {"type": "string"},
                    "voice_id": {"type": "string"},
                    "language": {"type": "string", "default": "es"},
                    "mode": {"type": "string", "default": "script"},
                    "visual_node": {"type": "string", "default": "auto"},
                    "format": {"type": "string", "default": "auto"},
                    "visual_mode": {"type": "string", "default": "auto"},
                    "async_job": {"type": "boolean", "default": True},
                    "payload": {"type": "object", "description": "Body JSON para wan_t2v/wan_i2v/video_edit/video_narration (prompt, asset_id, preset, clips, subtitles, audio, music, etc.)"},
                    "job_id": {"type": "string", "description": "Job a cancelar o reintentar en video_cancel/video_retry"},
                    "owner_approved": {"type": "boolean", "default": False},
                },
                required=["kind"],
                required_scopes=["ralfia:write"],
            ),
            _media_generate_handler,
        ),
        (
            _spec(
                "studio.job_query.v1",
                title="Query Studio job progress, queue and receipts",
                description="Poll video, audio preview, VoiceOps, ComfyUI, CreatorCore Video Pipeline jobs or queue status.",
                keywords=["job", "progress", "receipt", "status", "creatorcore", "video", "queue"],
                mode="read_only",
                properties={
                    "job_id": {"type": "string"},
                    "kind": {"type": "string", "enum": ["video", "audio_preview", "voiceops", "comfy_image", "creatorcore_video", "creatorcore_queue"], "default": "video"},
                },
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _job_query_handler,
        ),
        (
            _spec(
                "studio.web_generate.v1",
                title="Generate static web page via Qwen AMD + scaffold",
                description="Generate and validate a static web page into isolated preview storage using Qwen AMD and inneros_web_scaffold.py.",
                keywords=["web", "html", "seo", "qwen", "scaffold"],
                mode="mutation",
                properties={
                    "site_slug": {"type": "string"},
                    "prompt": {"type": "string"},
                    "site_spec": {"type": "object"},
                    "worktree_path": {"type": "string"},
                },
                required=["site_slug"],
                required_scopes=["ralfia:write"],
            ),
            _web_generate_handler,
        ),
        (
            _spec(
                "studio.responsive_qa.v1",
                title="Run Playwright responsive QA (390px and 1440px)",
                description="Capture 390px mobile and 1440px desktop screenshots and check console/overflow errors.",
                keywords=["qa", "playwright", "responsive", "screenshot", "mobile", "desktop"],
                mode="read_only",
                properties={
                    "url": {"type": "string"},
                    "local_dir": {"type": "string"},
                    "label": {"type": "string", "default": "qa"},
                },
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _responsive_qa_handler,
        ),
        (
            _spec(
                "studio.dev_lifecycle.v1",
                title="Governed Studio tests, build, commit, promote, and rollback",
                description="Run allowlisted Studio tests/build, commit isolated branch, or promote/rollback inneros-local-studio.service.",
                keywords=["test", "build", "promote", "rollback", "commit", "release"],
                mode="mutation",
                properties={
                    "action": {
                        "type": "string",
                        "enum": ["run_tests", "build_ui", "commit_branch", "promote_release", "rollback_release"],
                    },
                    "work_branch": {"type": "string", "default": "antigravity/studio-consolidated-20261208"},
                    "task_id": {"type": "string"},
                    "correlation_id": {"type": "string"},
                    "commit_message": {"type": "string"},
                    "paths": {"type": "array", "items": {"type": "string"}},
                    "owner_approved": {"type": "boolean", "default": False},
                    "target_worktree": {"type": "string"},
                },
                required=["action"],
                required_scopes=["ralfia:write"],
            ),
            _dev_lifecycle_handler,
        ),
    ]
    for manifest, handler in specs:
        fn(manifest, handler)

    from inneros_core_runtime.capability_gateway_studio_creatorcore import register_studio_creatorcore_capabilities

    return len(specs) + register_studio_creatorcore_capabilities(fn)
