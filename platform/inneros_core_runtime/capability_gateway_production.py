"""CreatorCore Production Director V1 MCP capability (studio.production.v1)."""
from __future__ import annotations

from typing import Any, Callable, Optional

from inneros_core_runtime import production_director as pd


def _handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    _ = context
    action = str(parameters.get("action") or "list").strip().lower()
    pid = str(parameters.get("production_id") or "").strip()
    if action == "create":
        res = pd.create_production(parameters)
        if res.get("ok") and parameters.get("auto_start"):
            if not parameters.get("owner_approved"):
                return {"ok": False, "error": "owner_approved_required_for_production_start", "production_id": res.get("production_id")}
            started = pd.start_production(res["production_id"])
            res.update({"started": started.get("ok"), "status": started.get("status", res.get("status"))})
        return res
    if action == "list":
        return pd.list_productions(limit=int(parameters.get("limit") or 30))
    if not pid:
        return {"ok": False, "error": "production_id_required"}
    if action == "update":
        return pd.update_production(pid, parameters)
    if action == "validate":
        return pd.validate_production(pid)
    if action == "status":
        return pd.production_status(pid)
    if action == "review":
        return pd.review_production(pid)
    if action == "export":
        return pd.export_production(pid)
    if action in {"start", "pause", "resume", "retry", "cancel"}:
        if not parameters.get("owner_approved"):
            return {"ok": False, "error": "owner_approved_required_for_production_control"}
        fn = {"start": pd.start_production, "pause": pd.pause_production, "resume": pd.resume_production, "retry": pd.retry_production, "cancel": pd.cancel_production}[action]
        return fn(pid)
    return {"ok": False, "error": f"UNKNOWN_ACTION:{action}"}


def register_production_capabilities(register_fn: Optional[Callable[..., Any]] = None) -> int:
    if register_fn is None:
        from inneros_core_runtime.capability_gateway import register_capability

        register_fn = register_capability
    spec = {
        "capability_id": "studio.production.v1",
        "version": "1.0.0",
        "title": "CreatorCore Production Director — orquestación audiovisual integral",
        "domain": "audiovisual_studio",
        "risk_class": "medium",
        "mode": "mutation",
        "description": (
            "Orquesta una producción audiovisual completa desde guion/proyecto hasta MP4 final y artefactos "
            "universales, con preflight real, narración Kokoro, planificación visual, montaje FFmpeg, QA, "
            "revisión privada y control durable pause/resume/retry/cancel. No publica automáticamente."
        ),
        "keywords": ["production", "director", "documental", "innerspark", "orchestrator", "video", "creatorcore"],
        "parameters_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "update", "validate", "start", "status", "pause", "resume", "retry", "cancel", "review", "export", "list"], "default": "list"},
                "production_id": {"type": "string"},
                "project_id": {"type": "string"},
                "manifest": {"type": "object"},
                "scope": {"type": "string", "enum": ["demo_25s", "full"], "default": "demo_25s"},
                "target_seconds": {"type": "number"},
                "visual_profile": {"type": "string", "enum": ["express", "balanced_cinematic", "cinematic", "maximum"]},
                "resolution": {"type": "object"},
                "image_quality": {"type": "string", "enum": ["draft", "standard", "cinematic"], "default": "cinematic"},
                "local_motion": {"type": "string"},
                "transition": {"type": "string", "enum": ["cut", "fade", "fadeblack", "wipeleft", "smoothleft"]},
                "transition_sec": {"type": "number"},
                "voice_id": {"type": "string", "default": "kokoro:em_alex"},
                "voice_speed": {"type": "number", "default": 0.94},
                "pause_ms": {"type": "integer"},
                "paragraph_pause_ms": {"type": "integer"},
                "lead_in_ms": {"type": "integer"},
                "tail_ms": {"type": "integer"},
                "language": {"type": "string", "enum": ["es", "en"]},
                "chapters": {"type": "array", "items": {"type": "object"}},
                "fit_to_narration": {"type": "boolean", "default": True},
                "tail_padding_sec": {"type": "number", "default": 2.0},
                "auto_start": {"type": "boolean", "default": False},
                "owner_approved": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 30},
            },
            "required": ["action"],
        },
        "required_scopes": ["ralfia:write"],
        "execution_node_hint": "intel-1.4",
    }
    register_fn(spec, _handler)
    return 1
