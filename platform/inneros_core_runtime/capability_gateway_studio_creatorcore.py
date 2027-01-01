"""CreatorCore studio.* capability contracts (storyboard, GPU, storage, documentary, voices, assets)."""

from __future__ import annotations

from typing import Any, Callable, Optional

from inneros_core_runtime import studio_design_pack as sdp
from inneros_core_runtime.capability_gateway_studio import _media_generate_handler, _spec, _studio_http
from inneros_core_runtime.studio_gpu_arbiter import gpu_switch_status, request_amd_mode_switch


def _studio_result(res: dict[str, Any]) -> dict[str, Any]:
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "studio_http_failed", "status": res.get("status"), "detail": res}
    data = res.get("data")
    if isinstance(data, dict):
        return data
    return {"ok": True, "data": data, "status": res.get("status")}


def _storyboard_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    action = str(parameters.get("action") or "list").strip().lower()
    sb_id = str(parameters.get("storyboard_id") or parameters.get("sb_id") or "").strip()
    shot_id = str(parameters.get("shot_id") or "").strip()

    if action == "list":
        return _studio_result(_studio_http("GET", "/api/storyboards"))
    if action == "get":
        if not sb_id:
            return {"ok": False, "error": "storyboard_id_required"}
        return _studio_result(_studio_http("GET", f"/api/storyboards/{sb_id}"))
    if action == "create":
        body = parameters.get("storyboard") if isinstance(parameters.get("storyboard"), dict) else parameters
        return _studio_result(_studio_http("POST", "/api/storyboards", body=body, timeout=30.0))
    if action == "propose":
        return _studio_result(
            _studio_http(
                "POST",
                "/api/storyboards/propose",
                body={
                    "title": parameters.get("title"),
                    "brief": parameters.get("brief"),
                    "format": parameters.get("format", "16:9"),
                    "art_style": parameters.get("art_style", "tech_documentary"),
                },
                timeout=120.0,
            )
        )
    if action == "update_shot":
        if not sb_id or not shot_id:
            return {"ok": False, "error": "storyboard_id_and_shot_id_required"}
        patch = parameters.get("patch") if isinstance(parameters.get("patch"), dict) else parameters
        return _studio_result(
            _studio_http("PATCH", f"/api/storyboards/{sb_id}/shots/{shot_id}", body=patch, timeout=30.0)
        )
    if action == "render_shot":
        if not sb_id or not shot_id:
            return {"ok": False, "error": "storyboard_id_and_shot_id_required"}
        if not parameters.get("owner_approved"):
            return {"ok": False, "error": "owner_approved_required_for_render"}
        return _studio_result(
            _studio_http("POST", f"/api/storyboards/{sb_id}/shots/{shot_id}/render", body={}, timeout=60.0)
        )
    if action == "render":
        if not sb_id:
            return {"ok": False, "error": "storyboard_id_required"}
        if not parameters.get("owner_approved"):
            return {"ok": False, "error": "owner_approved_required_for_render"}
        return _studio_result(_studio_http("POST", f"/api/storyboards/{sb_id}/render", body={}, timeout=60.0))
    if action == "export_meta":
        kind = str(parameters.get("export_kind") or "receipt").strip()
        if not sb_id:
            return {"ok": False, "error": "storyboard_id_required"}
        return {
            "ok": True,
            "storyboard_id": sb_id,
            "export_kind": kind,
            "studio_path": f"/api/storyboards/{sb_id}/exports/{kind}",
            "note": "Binary export via Studio private URL; capability returns path only.",
        }
    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def _animation_3d_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    action = str(parameters.get("action") or "capabilities").strip().lower()
    if action == "capabilities":
        director = _studio_result(_studio_http("GET", "/api/director/capabilities"))
        motion = _studio_result(_studio_http("GET", "/api/motion/capabilities"))
        return {"ok": True, "director": director, "motion": motion}
    if action == "generate_motion_clip":
        if not parameters.get("owner_approved"):
            return {"ok": False, "error": "owner_approved_required_for_motion_clip"}
        body = {
            "prompt": parameters.get("prompt"),
            "camera_motion": parameters.get("camera_motion", ""),
            "width": int(parameters.get("width") or 512),
            "height": int(parameters.get("height") or 320),
            "frames": int(parameters.get("frames") or 49),
            "steps": int(parameters.get("steps") or 10),
            "seed": int(parameters.get("seed") or 101),
        }
        return _studio_result(_studio_http("POST", "/api/motion/clips", body=body, timeout=90.0))
    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def _gpu_profile_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    action = str(parameters.get("action") or "state").strip().lower()
    if action == "state":
        studio = _studio_result(_studio_http("GET", "/api/gpu/state"))
        arbiter = gpu_switch_status()
        return {"ok": True, "studio_gpu_manager": studio, "amd_gpu_switch_arbiter": arbiter}
    if action == "switch":
        profile = str(parameters.get("profile") or "").strip()
        if not profile:
            return {"ok": False, "error": "profile_required"}
        owner_approved = bool(parameters.get("owner_approved") or parameters.get("owner_authorized"))
        reason = str(parameters.get("reason") or "studio.gpu_profile.v1")
        studio_res = _studio_result(
            _studio_http(
                "POST",
                "/api/gpu/profile",
                body={
                    "profile": profile,
                    "owner_approved": owner_approved,
                    "owner_authorized": owner_approved,
                    "reason": reason,
                },
                timeout=90.0,
            )
        )
        arbiter_res = request_amd_mode_switch(profile, owner_approved=owner_approved, reason=reason)
        ok = bool(studio_res.get("ok", False)) and bool(arbiter_res.get("ok", False) or arbiter_res.get("skipped"))
        return {"ok": ok, "studio": studio_res, "amd_arbiter": arbiter_res}
    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def _storage_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    action = str(parameters.get("action") or "inventory").strip().lower()
    if action == "inventory":
        return _studio_result(_studio_http("GET", "/api/storage/inventory"))
    if action == "prune":
        max_age = int(parameters.get("max_age_hours") or 72)
        return _studio_result(_studio_http("POST", f"/api/storage/prune?max_age_hours={max_age}", body={}, timeout=60.0))
    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def _documentary_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    action = str(parameters.get("action") or "list").strip().lower()
    project_id = str(parameters.get("project_id") or "").strip()
    chapter_id = str(parameters.get("chapter_id") or "").strip()

    if action == "list":
        return _studio_result(_studio_http("GET", "/api/documentaries"))
    if action in {"create", "import_project"}:
        body = parameters.get("project") if isinstance(parameters.get("project"), dict) else parameters
        body = {k: v for k, v in body.items() if k not in {"action", "owner_approved", "project"}}
        return _studio_result(_studio_http("POST", "/api/documentaries", body=body, timeout=30.0))
    if action in {"update_project", "update"}:
        if not project_id:
            return {"ok": False, "error": "project_id_required"}
        body = parameters.get("patch") if isinstance(parameters.get("patch"), dict) else parameters
        body = {k: v for k, v in body.items() if k not in {"action", "project_id", "project", "patch", "owner_approved"}}
        return _studio_result(_studio_http("PATCH", f"/api/documentaries/{project_id}", body=body, timeout=30.0))
    if action == "update_chapter":
        if not project_id or not chapter_id:
            return {"ok": False, "error": "project_id_and_chapter_id_required"}
        patch = parameters.get("patch") if isinstance(parameters.get("patch"), dict) else parameters
        return _studio_result(
            _studio_http("PATCH", f"/api/documentaries/{project_id}/chapters/{chapter_id}", body=patch, timeout=30.0)
        )
    if action == "render_chapter":
        if not project_id or not chapter_id:
            return {"ok": False, "error": "project_id_and_chapter_id_required"}
        if not parameters.get("owner_approved"):
            return {"ok": False, "error": "owner_approved_required_for_render"}
        body = {
            "voice": parameters.get("voice", "qwen3_tts"),
            "visual_mode": parameters.get("visual_mode", "hybrid"),
            "style": parameters.get("style", "tech_documentary"),
            "visual_node": parameters.get("visual_node", "auto"),
        }
        return _studio_result(
            _studio_http(
                "POST",
                f"/api/documentaries/{project_id}/chapters/{chapter_id}/render",
                body=body,
                timeout=60.0,
            )
        )
    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def _local_visuals_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    action = str(parameters.get("action") or "capabilities").strip().lower()
    if action == "capabilities":
        return _studio_result(_studio_http("GET", "/api/video/local-visuals/capabilities", timeout=20.0))
    if action == "generate_image":
        body = {
            "prompt": parameters.get("prompt"),
            "negative_prompt": parameters.get("negative_prompt") or "",
            "art_style": parameters.get("art_style") or "cinematic",
            "quality_profile": parameters.get("quality_profile") or "cinematic",
            "aspect": parameters.get("aspect") or "16:9",
            "seed": int(parameters.get("seed") or 42),
            "project_id": parameters.get("project_id"),
            "tenant_id": parameters.get("tenant_id") or context.get("tenant_id") or "innerchispa",
            "filename": parameters.get("filename"),
            "use_cache": bool(parameters.get("use_cache", True)),
        }
        if not body["prompt"]:
            return {"ok": False, "error": "prompt_required"}
        return _studio_result(_studio_http("POST", "/api/video/local-visuals/images/generate", body=body, timeout=650.0))
    if action == "render_motion":
        body = {
            "image_asset_id": parameters.get("image_asset_id"),
            "duration_sec": float(parameters.get("duration_sec") or 6.0),
            "width": int(parameters.get("width") or 1920),
            "height": int(parameters.get("height") or 1080),
            "fps": int(parameters.get("fps") or 24),
            "motion": parameters.get("motion") or "auto",
            "project_id": parameters.get("project_id"),
            "tenant_id": parameters.get("tenant_id") or context.get("tenant_id") or "innerchispa",
            "filename": parameters.get("filename"),
        }
        if not body["image_asset_id"]:
            return {"ok": False, "error": "image_asset_id_required"}
        return _studio_result(_studio_http("POST", "/api/video/local-visuals/motion/render", body=body, timeout=650.0))
    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def _voice_compare_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    action = str(parameters.get("action") or "list_samples").strip().lower()
    if action == "audit":
        return _studio_result(_studio_http("GET", "/api/voice/audit"))
    if action == "list_samples":
        return _studio_result(_studio_http("GET", "/api/voice/compare"))
    if action == "run_compare":
        body = {
            "text_es": parameters.get("text_es", ""),
            "text_en": parameters.get("text_en", ""),
            "engines": parameters.get("engines") or ["xtts", "qwen3_tts", "chatterbox"],
        }
        return _studio_result(_studio_http("POST", "/api/voice/compare", body=body, timeout=120.0))
    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def _assets_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    action = str(parameters.get("action") or "list_brand").strip().lower()
    tenant_id = str(parameters.get("tenant_id") or context.get("tenant_id") or "innerchispa").strip()
    if action in {"list_brand", "brand"}:
        return _studio_result(_studio_http("GET", "/api/assets"))
    if action == "list":
        query = ""
        if parameters.get("kind"):
            query = f"?kind={parameters.get('kind')}"
        return _studio_result(_studio_http("GET", f"/api/video/assets{query}", timeout=20.0))
    if action in {"prepare_binary_upload", "prepare_signed_upload", "prepare_ingest"}:
        body = {
            "filename": parameters.get("filename"),
            "mime": parameters.get("mime"),
            "sha256_expected": parameters.get("sha256_expected"),
            "tenant_id": tenant_id,
            "kind": parameters.get("kind") or "image",
            "project_id": parameters.get("project_id"),
            "metadata": parameters.get("metadata") if isinstance(parameters.get("metadata"), dict) else {},
            "size_bytes_max": parameters.get("size_bytes_max"),
        }
        if not body.get("filename") or not body.get("mime") or not body.get("sha256_expected"):
            return {"ok": False, "error": "filename_mime_sha256_expected_required"}
        return _studio_result(_studio_http("POST", "/api/video/assets/ingest/prepare", body=body, timeout=30.0))
    if action in {"commit_binary_upload", "commit_signed_upload", "commit_ingest"}:
        body = {
            "ingest_id": parameters.get("ingest_id"),
            "tenant_id": tenant_id,
            "sha256_expected": parameters.get("sha256_expected"),
            "asset_id": parameters.get("asset_id"),
            "signed_token": parameters.get("signed_token"),
        }
        if not body.get("ingest_id") or not body.get("sha256_expected"):
            return {"ok": False, "error": "ingest_id_and_sha256_expected_required"}
        return _studio_result(_studio_http("POST", "/api/video/assets/ingest/commit", body=body, timeout=60.0))
    if action == "register":
        body = parameters.get("payload") if isinstance(parameters.get("payload"), dict) else {}
        body = dict(body)
        for key in (
            "filename",
            "kind",
            "mime",
            "content_base64",
            "source_url",
            "project_id",
            "metadata",
            "sha256_expected",
            "tenant_id",
        ):
            if key not in body and key in parameters:
                body[key] = parameters[key]
        if "tenant_id" not in body:
            body["tenant_id"] = tenant_id
        if not body.get("filename"):
            return {"ok": False, "error": "filename_required"}
        if bool(body.get("content_base64")) == bool(body.get("source_url")):
            return {"ok": False, "error": "content_base64_or_source_url_exactly_one_required"}
        return _studio_result(_studio_http("POST", "/api/video/assets", body=body, timeout=180.0))
    if action in {"register_from_artifact", "import_artifact"}:
        from inneros_core_runtime import universal_artifacts as ua

        artifact_id = str(parameters.get("artifact_id") or "").strip()
        sha_expected = str(parameters.get("sha256_expected") or "").strip().lower()
        asset_id = str(parameters.get("asset_id") or "").strip()
        if not artifact_id:
            return {"ok": False, "error": "artifact_id_required"}
        meta = ua.get_artifact(artifact_id=artifact_id, tenant_id=tenant_id)
        if not meta.get("ok"):
            return {"ok": False, "error": meta.get("error") or "artifact_not_found"}
        art = meta.get("artifact") or {}
        if sha_expected and str(art.get("sha256") or "").lower() != sha_expected:
            return {"ok": False, "error": "sha256_expected_mismatch"}
        mime = str(art.get("mime_type") or parameters.get("mime") or "image/png")
        if not mime.startswith("image/"):
            return {"ok": False, "error": "artifact_must_be_image"}
        filename = str(parameters.get("filename") or art.get("download_filename") or art.get("original_filename") or "chatgpt_image.png")
        reg_body = {
            "filename": filename,
            "kind": "image",
            "mime": mime,
            "source_url": meta.get("download_url") or meta.get("playback_url") or "",
            "tenant_id": tenant_id,
            "project_id": parameters.get("project_id") or art.get("project_id") or "",
            "metadata": {
                "artifact_id": artifact_id,
                "source_app": "chatgpt",
                **(parameters.get("metadata") if isinstance(parameters.get("metadata"), dict) else {}),
            },
            "sha256_expected": str(art.get("sha256") or sha_expected or ""),
        }
        if not reg_body["source_url"]:
            return {"ok": False, "error": "artifact_delivery_url_missing"}
        if asset_id:
            reg_body["metadata"]["expected_asset_id"] = asset_id
        return _studio_result(_studio_http("POST", "/api/video/assets", body=reg_body, timeout=180.0))
    if action == "get":
        asset_id = str(parameters.get("asset_id") or "").strip()
        if not asset_id:
            return {"ok": False, "error": "asset_id_required"}
        return _studio_result(_studio_http("GET", f"/api/video/assets/{asset_id}", timeout=20.0))
    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def _design_pack_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    action = str(parameters.get("action") or "get_pack").strip().lower()
    if action == "get_pack":
        return {"ok": True, "pack": sdp.STUDIO_DESIGN_PACK_V5}
    if action == "propose_storyboard":
        body = sdp.merge_storyboard_propose(
            title=str(parameters.get("title") or ""),
            brief=str(parameters.get("brief") or ""),
            format_=parameters.get("format"),
            art_style=parameters.get("art_style"),
        )
        if not body["brief"]:
            return {"ok": False, "error": "brief_required"}
        proposed = _studio_result(
            _studio_http("POST", "/api/storyboards/propose", body=body, timeout=120.0)
        )
        if isinstance(proposed, dict):
            proposed.setdefault("design_pack", sdp.PACK_ID)
        return proposed
    if action == "queue_hero_image":
        merged = sdp.merge_comfy_image_params(parameters)
        if not merged["prompt"]:
            return {"ok": False, "error": "prompt_required"}
        if not parameters.get("owner_approved"):
            return {"ok": False, "error": "owner_approved_required_for_comfy_queue"}
        img_params = {
            "kind": "image",
            "prompt": merged["prompt"],
            "steps": merged["steps"],
            "width": merged["width"],
            "height": merged["height"],
        }
        out = _media_generate_handler(img_params, context)
        if out.get("ok"):
            out["design_pack"] = sdp.PACK_ID
            out["checkpoint"] = merged["checkpoint"]
        return out
    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def _dev_agent_runtime_instance() -> Any:
    """Open the same durable SQLite runtime used by the DevStudio proxy.

    The proxy owns the worker; MCP only enqueues/reads/governs tasks. No
    second worker is started here, so there is a single OpenCode executor.
    """
    import sys
    from pathlib import Path

    scripts = Path("/home/rlopez/inneros/inneros_core/platform/scripts")
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from inneros_dev_agent_runtime import DevAgentRuntime

    inst = getattr(_dev_agent_runtime_instance, "_instance", None)
    if inst is None:
        inst = DevAgentRuntime(client=None, upstream="http://127.0.0.1:8787", auth_provider=lambda: "", logger=None)
        _dev_agent_runtime_instance._instance = inst
    return inst


def _dev_agent_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    _ = context
    action = str(parameters.get("action") or "list").strip().lower()
    rt = _dev_agent_runtime_instance()
    task_id = str(parameters.get("task_id") or "").strip()

    if action == "list":
        try:
            limit = int(parameters.get("limit") or 20)
        except Exception:
            limit = 20
        status = str(parameters.get("status") or "").strip() or None
        tasks = rt.list_tasks(limit=limit, status=status)
        return {"ok": True, "count": len(tasks), "tasks": tasks}
    if action == "memory":
        try:
            limit = int(parameters.get("limit") or 10)
        except Exception:
            limit = 10
        repo = str(parameters.get("repo") or "").strip()
        return rt.get_project_memory(repo=repo, limit=limit)
    if action == "repo_map":
        repo = str(parameters.get("repo") or "Rafa-Innerchispa/inneros-local-studio").strip()
        return rt.get_repo_map(repo=repo, refresh=bool(parameters.get("refresh", False)))
    if action == "cleanup":
        dry_run = bool(parameters.get("dry_run", True))
        if not dry_run and not parameters.get("owner_approved"):
            return {"ok": False, "error": "owner_approved_required_for_cleanup"}
        try:
            keep_last = int(parameters.get("keep_last") or 20)
            max_age_days = float(parameters.get("max_age_days") if parameters.get("max_age_days") is not None else 14)
        except Exception:
            return {"ok": False, "error": "invalid_cleanup_parameters"}
        return rt.cleanup_worktrees(keep_last=keep_last, max_age_days=max_age_days, dry_run=dry_run)
    if action == "get":
        if not task_id:
            return {"ok": False, "error": "task_id_required"}
        task = rt.get_task(task_id)
        if not task:
            return {"ok": False, "error": "task_not_found"}
        return {"ok": True, "task": task}
    if action == "create":
        prompt = str(parameters.get("prompt") or "").strip()
        if not prompt:
            return {"ok": False, "error": "prompt_required"}
        repo = str(parameters.get("repo") or "Rafa-Innerchispa/inneros-local-studio").strip()
        title = str(parameters.get("title") or "").strip() or None
        return rt.create_task(prompt=prompt, repo=repo, owner="mcp", title=title)
    if action in {"approve", "reject", "retry", "cancel", "publish"}:
        if not parameters.get("owner_approved"):
            return {"ok": False, "error": "owner_approved_required_for_task_governance"}
        if not task_id:
            return {"ok": False, "error": "task_id_required"}
        fn = getattr(rt, f"{action}_task")
        if action == "publish":
            return fn(task_id, note=str(parameters.get("note") or ""), actor="mcp", create_pr=bool(parameters.get("create_pr", False)))
        return fn(task_id, note=str(parameters.get("note") or ""), actor="mcp")
    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def register_studio_creatorcore_capabilities(
    register_fn: Optional[Callable[[dict[str, Any], Optional[Callable[..., Any]]], None]] = None,
) -> int:
    fn = register_fn
    if fn is None:
        from inneros_core_runtime.capability_gateway import register_capability

        fn = register_capability

    profile_enum = [
        "ai_inference",
        "image_production",
        "video_production",
        "hybrid_light",
        "audio_production",
        "automatic",
    ]
    specs = [
        (
            _spec(
                "studio.local_visuals.v1",
                title="CreatorCore local visuals — ComfyUI Intel images + FFmpeg motion",
                description="Capacidades de imágenes locales (RealVisXL/ComfyUI Intel), generación de imagen por prompt/seed y render de movimiento cinematográfico local (zoom/pan/parallax) sin Wan ni AMD.",
                keywords=["local", "images", "comfyui", "realvisxl", "motion", "zoompan", "ffmpeg", "creatorcore"],
                mode="mutation",
                properties={
                    "action": {"type": "string", "enum": ["capabilities", "generate_image", "render_motion"], "default": "capabilities"},
                    "prompt": {"type": "string"},
                    "negative_prompt": {"type": "string"},
                    "art_style": {"type": "string"},
                    "quality_profile": {"type": "string", "enum": ["draft", "standard", "cinematic"], "default": "cinematic"},
                    "aspect": {"type": "string", "enum": ["16:9", "9:16"], "default": "16:9"},
                    "seed": {"type": "integer"},
                    "image_asset_id": {"type": "string"},
                    "duration_sec": {"type": "number"},
                    "width": {"type": "integer"},
                    "height": {"type": "integer"},
                    "fps": {"type": "integer"},
                    "motion": {"type": "string", "enum": ["auto", "zoom_in", "zoom_out", "pan_left", "pan_right", "tilt_up", "tilt_down", "diagonal", "parallax"]},
                    "project_id": {"type": "string"},
                    "tenant_id": {"type": "string"},
                    "filename": {"type": "string"},
                    "use_cache": {"type": "boolean", "default": True},
                },
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _local_visuals_handler,
        ),
        (
            _spec(
                "studio.storyboard.v1",
                title="CreatorCore storyboard & Scene Director",
                description="List, propose, edit, and (with approval) render storyboards via inneros-local-studio.",
                keywords=["storyboard", "scene_director", "shots", "creatorcore"],
                mode="mutation",
                properties={
                    "action": {
                        "type": "string",
                        "enum": [
                            "list",
                            "get",
                            "create",
                            "propose",
                            "update_shot",
                            "render_shot",
                            "render",
                            "export_meta",
                        ],
                        "default": "list",
                    },
                    "storyboard_id": {"type": "string"},
                    "sb_id": {"type": "string"},
                    "shot_id": {"type": "string"},
                    "storyboard": {"type": "object"},
                    "title": {"type": "string"},
                    "brief": {"type": "string"},
                    "format": {"type": "string"},
                    "art_style": {"type": "string"},
                    "patch": {"type": "object"},
                    "export_kind": {"type": "string"},
                    "owner_approved": {"type": "boolean", "default": False},
                },
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _storyboard_handler,
        ),
        (
            _spec(
                "studio.animation_3d.v1",
                title="CreatorCore 3D templates & motion clips",
                description="Expose 3D templates and LTX/Wan motion clip generation on governed Studio endpoints.",
                keywords=["animation_3d", "motion", "ltx", "creatorcore"],
                mode="mutation",
                properties={
                    "action": {"type": "string", "enum": ["capabilities", "generate_motion_clip"], "default": "capabilities"},
                    "prompt": {"type": "string"},
                    "camera_motion": {"type": "string"},
                    "width": {"type": "integer"},
                    "height": {"type": "integer"},
                    "frames": {"type": "integer"},
                    "steps": {"type": "integer"},
                    "seed": {"type": "integer"},
                    "owner_approved": {"type": "boolean", "default": False},
                },
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _animation_3d_handler,
        ),
        (
            _spec(
                "studio.gpu_profile.v1",
                title="CreatorCore GPU profiles with gpu_switch arbiter",
                description="Read Studio gpu_manager telemetry and switch profiles; AMD mode changes go through gpu_switch when owner-approved.",
                keywords=["gpu", "vram", "profile", "gpu_switch", "creatorcore"],
                mode="mutation",
                properties={
                    "action": {"type": "string", "enum": ["state", "switch"], "default": "state"},
                    "profile": {"type": "string", "enum": profile_enum},
                    "reason": {"type": "string"},
                    "owner_approved": {"type": "boolean", "default": False},
                    "owner_authorized": {"type": "boolean", "default": False},
                },
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _gpu_profile_handler,
        ),
        (
            _spec(
                "studio.storage.v1",
                title="CreatorCore SSD inventory & cache prune",
                description="Read-only storage inventory and governed prune of regenerable Studio caches.",
                keywords=["storage", "ssd", "inventory", "creatorcore"],
                mode="mutation",
                properties={
                    "action": {"type": "string", "enum": ["inventory", "prune"], "default": "inventory"},
                    "max_age_hours": {"type": "integer", "default": 72},
                },
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _storage_handler,
        ),
        (
            _spec(
                "studio.documentary.v1",
                title="CreatorCore documentary projects & chapters",
                description="List/create documentary projects, update chapters, and queue renders with owner approval.",
                keywords=["documentary", "chapters", "creatorcore"],
                mode="mutation",
                properties={
                    "action": {
                        "type": "string",
                        "enum": ["list", "create", "import_project", "update_project", "update_chapter", "render_chapter"],
                        "default": "list",
                    },
                    "project_id": {"type": "string"},
                    "chapter_id": {"type": "string"},
                    "project": {"type": "object"},
                    "patch": {"type": "object"},
                    "voice": {"type": "string"},
                    "visual_mode": {"type": "string"},
                    "style": {"type": "string"},
                    "visual_node": {"type": "string"},
                    "title": {"type": "string"},
                    "subtitle": {"type": "string"},
                    "brand": {"type": "string"},
                    "format": {"type": "string"},
                    "target_seconds": {"type": "number"},
                    "duration_sec": {"type": "number"},
                    "target_minutes": {"type": "number"},
                    "language": {"type": "string", "enum": ["es", "en"]},
                    "chapters": {"type": "array", "items": {"type": "object"}},
                    "owner_approved": {"type": "boolean", "default": False},
                },
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _documentary_handler,
        ),
        (
            _spec(
                "studio.voice_compare.v1",
                title="CreatorCore voice A/B (Kokoro, Qwen3-TTS, Chatterbox)",
                description="Audit voice engines and run ES/EN comparison samples via Studio voice_engine.",
                keywords=["voice", "kokoro", "qwen3_tts", "chatterbox", "creatorcore"],
                mode="mutation",
                properties={
                    "action": {
                        "type": "string",
                        "enum": ["list_samples", "run_compare", "audit"],
                        "default": "list_samples",
                    },
                    "text_es": {"type": "string"},
                    "text_en": {"type": "string"},
                    "engines": {"type": "array", "items": {"type": "string"}},
                },
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _voice_compare_handler,
        ),
        (
            _spec(
                "studio.assets.v1",
                title="CreatorCore assets — ingestión, registro SHA-256 y biblioteca",
                description="Registra imágenes/audio/video/guiones/manifiestos por base64 o URL HTTPS pública, lista y consulta asset_id persistentes; conserva la biblioteca de marca.",
                keywords=["assets", "library", "brands", "creatorcore", "upload", "sha256", "asset_id", "ingest"],
                mode="mutation",
                properties={
                    "action": {
                        "type": "string",
                        "enum": [
                            "list_brand",
                            "list",
                            "register",
                            "get",
                            "prepare_binary_upload",
                            "commit_binary_upload",
                            "register_from_artifact",
                        ],
                        "default": "list_brand",
                    },
                    "asset_id": {"type": "string"},
                    "artifact_id": {"type": "string"},
                    "ingest_id": {"type": "string"},
                    "tenant_id": {"type": "string"},
                    "kind": {"type": "string", "enum": ["auto", "image", "audio", "video", "script", "manifest", "brand", "binary"], "default": "auto"},
                    "filename": {"type": "string"},
                    "mime": {"type": "string"},
                    "content_base64": {"type": "string"},
                    "source_url": {"type": "string"},
                    "project_id": {"type": "string"},
                    "metadata": {"type": "object"},
                    "sha256_expected": {"type": "string"},
                    "signed_token": {"type": "string"},
                    "size_bytes_max": {"type": "integer"},
                    "payload": {"type": "object"},
                },
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _assets_handler,
        ),
        (
            _spec(
                "studio.design_pack.v1",
                title="Local Design Studio V5 editorial pack",
                description="Read V5 presets (ComfyUI RealVisXL, storyboard styles); propose storyboards or queue hero frames with owner approval.",
                keywords=["design_pack", "v5", "editorial", "realvisxl", "creatorcore"],
                mode="mutation",
                properties={
                    "action": {
                        "type": "string",
                        "enum": ["get_pack", "propose_storyboard", "queue_hero_image"],
                        "default": "get_pack",
                    },
                    "title": {"type": "string"},
                    "brief": {"type": "string"},
                    "format": {"type": "string"},
                    "art_style": {"type": "string"},
                    "prompt": {"type": "string"},
                    "steps": {"type": "integer"},
                    "width": {"type": "integer"},
                    "height": {"type": "integer"},
                    "checkpoint": {"type": "string"},
                    "owner_approved": {"type": "boolean", "default": False},
                },
                required=[],
                required_scopes=["ralfia:read"],
            ),
            _design_pack_handler,
        ),
        (
            _spec(
                "studio.dev_agent.v1",
                title="InnerOS Dev Agent — tareas de desarrollo persistentes",
                description=(
                    "Crea, lista, consulta y gobierna tareas de desarrollo de Qwen/OpenCode en worktrees aislados "
                    "(estado real, checkpoints, diff, evidencia de pruebas). No hace push ni publica; aprobar/rechazar/"
                    "reintentar/cancelar requieren owner_approved=true."
                ),
                keywords=["dev_agent", "codex", "qwen", "opencode", "worktree", "task", "devstudio", "agent"],
                mode="mutation",
                properties={
                    "action": {
                        "type": "string",
                        "enum": ["list", "get", "memory", "repo_map", "cleanup", "create", "approve", "reject", "retry", "cancel", "publish"],
                        "default": "list",
                    },
                    "task_id": {"type": "string"},
                    "prompt": {"type": "string"},
                    "title": {"type": "string"},
                    "repo": {
                        "type": "string",
                        "enum": [
                            "Rafa-Innerchispa/inneros-local-studio",
                            "Rafa-Innerchispa/innerops-agentic-platform",
                        ],
                        "default": "Rafa-Innerchispa/inneros-local-studio",
                    },
                    "status": {"type": "string"},
                    "limit": {"type": "integer", "default": 20},
                    "refresh": {"type": "boolean", "default": False},
                    "keep_last": {"type": "integer", "default": 20},
                    "max_age_days": {"type": "number", "default": 14},
                    "dry_run": {"type": "boolean", "default": True},
                    "note": {"type": "string"},
                    "create_pr": {"type": "boolean", "default": False},
                    "owner_approved": {"type": "boolean", "default": False},
                },
                required=["action"],
                required_scopes=["ralfia:write"],
            ),
            _dev_agent_handler,
        ),
    ]
    for manifest, handler in specs:
        fn(manifest, handler)
    return len(specs)
