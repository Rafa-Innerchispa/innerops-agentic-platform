"""Audiovisual Studio & Media capabilities for Capability Gateway.

Exposes XTTS-v2 voice synthesis, Rafael authorized voice cloning, Piper ONNX TTS,
Wav2Lip-GAN facial synchronization, and media job tracking under governance.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional

from inneros_core_runtime import studio_media_service as sms

logger = logging.getLogger(__name__)

_REGISTERED = False


def register_media_capabilities(
    register_fn: Optional[Callable[[Dict[str, Any], Optional[Callable[..., Any]]], None]] = None
) -> None:
    """Register all 6 audiovisual studio capabilities into Capability Gateway."""
    global _REGISTERED
    if _REGISTERED:
        return

    if register_fn is None:
        from inneros_core_runtime.capability_gateway import register_capability
        register_fn = register_capability

    # 1. voice.list_models.v1
    register_fn(
        {
            "capability_id": "voice.list_models.v1",
            "version": "1.0.0",
            "title": "List audiovisual studio models",
            "domain": "audiovisual_studio",
            "risk_class": "low",
            "mode": "read_only",
            "description": "Lists local and bounded models for voice synthesis (XTTS-v2, Piper, Edge-TTS), transcription (Whisper), and lip-sync (Wav2Lip-GAN).",
            "keywords": [
                "voice", "audio", "tts", "models", "xtts", "piper", "whisper",
                "wav2lip", "lipsync", "video", "speech", "studio", "rafael"
            ],
            "parameters_schema": {
                "type": "object",
                "properties": {},
            },
            "required_scopes": ["ralfia:read"],
            "execution_node_hint": "intel-1.4",
        },
        lambda params, ctx: sms.list_studio_models(),
    )

    # 2. voice.synthesize.v1
    register_fn(
        {
            "capability_id": "voice.synthesize.v1",
            "version": "1.0.0",
            "title": "Synthesize speech (TTS)",
            "domain": "audiovisual_studio",
            "risk_class": "low",
            "mode": "mutation",
            "description": "Generates audio from text using XTTS-v2 (authorized clone), Piper (es_ES ONNX), or Edge-TTS benchmark.",
            "keywords": [
                "voice", "tts", "synthesize", "audio", "speech", "xtts",
                "piper", "edge-tts", "rafael", "sound", "wav"
            ],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Text to synthesize into speech."},
                    "voice_id": {
                        "type": "string",
                        "description": "Model identifier (e.g. 'xtts:rafael', 'piper:es_ES-sharvard-medium', 'edge-tts:es-EC-LuisNeural').",
                        "default": "xtts:rafael",
                    },
                    "language": {
                        "type": "string",
                        "description": "Language code ('es', 'en', etc.).",
                        "default": "es",
                    },
                    "async_job": {
                        "type": "boolean",
                        "description": "Whether to run asynchronously and return a job_id (recommended) or block.",
                        "default": True,
                    },
                },
                "required": ["text"],
            },
            "required_scopes": ["ralfia:write"],
            "execution_node_hint": "intel-1.4",
        },
        lambda params, ctx: sms.synthesize_speech(
            text=params.get("text", ""),
            voice_id=params.get("voice_id", "xtts:rafael"),
            language=params.get("language", "es"),
            async_job=params.get("async_job", True),
        ),
    )

    # 3. voice.clone_authorized.v1
    register_fn(
        {
            "capability_id": "voice.clone_authorized.v1",
            "version": "1.0.0",
            "title": "Clone authorized voice (Rafael XTTS-v2)",
            "domain": "audiovisual_studio",
            "risk_class": "medium",
            "mode": "mutation",
            "description": "Synthesizes speech using Rafael's authorized voice clone profile in XTTS-v2 on NVIDIA RTX 3060.",
            "keywords": [
                "voice", "clone", "rafael", "xtts", "authorized", "speech", "audio", "tts"
            ],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Text to speak with Rafael's authorized voice."},
                    "language": {"type": "string", "description": "Language code (default 'es').", "default": "es"},
                    "async_job": {"type": "boolean", "description": "Asynchronous job execution.", "default": True},
                },
                "required": ["text"],
            },
            "required_scopes": ["ralfia:write"],
            "execution_node_hint": "intel-1.4",
        },
        lambda params, ctx: sms.voice_clone_authorized(
            text=params.get("text", ""),
            language=params.get("language", "es"),
            async_job=params.get("async_job", True),
        ),
    )

    # 4. video.lipsync.v1
    register_fn(
        {
            "capability_id": "video.lipsync.v1",
            "version": "1.0.0",
            "title": "Generate video lip-sync",
            "domain": "audiovisual_studio",
            "risk_class": "medium",
            "mode": "mutation",
            "description": "Generates facial lip-sync video using Wav2Lip-GAN on NVIDIA RTX 3060, syncing a face video with an audio track.",
            "keywords": [
                "video", "lipsync", "wav2lip", "facial", "sync", "face", "mp4", "studio", "rafael"
            ],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "face_video_path": {"type": "string", "description": "Absolute filesystem path to source MP4 video."},
                    "audio_path": {"type": "string", "description": "Absolute filesystem path to source WAV audio."},
                    "async_job": {"type": "boolean", "description": "Asynchronous job execution.", "default": True},
                    "pads": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "Padding [top, bottom, left, right] for mouth bounding box.",
                        "default": [0, 10, 0, 0],
                    },
                },
                "required": ["face_video_path", "audio_path"],
            },
            "required_scopes": ["ralfia:write"],
            "execution_node_hint": "intel-1.4",
        },
        lambda params, ctx: sms.execute_lipsync(
            face_video_path=params.get("face_video_path", ""),
            audio_path=params.get("audio_path", ""),
            async_job=params.get("async_job", True),
            pads=params.get("pads", [0, 10, 0, 0]),
        ),
    )

    # 5. media.job_status.v1
    register_fn(
        {
            "capability_id": "media.job_status.v1",
            "version": "1.0.0",
            "title": "Get media job status",
            "domain": "audiovisual_studio",
            "risk_class": "low",
            "mode": "read_only",
            "description": "Polls the progress and execution state of an asynchronous voice synthesis or lip-sync job.",
            "keywords": [
                "media", "job", "status", "progress", "voice", "video", "lipsync", "tts"
            ],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "Job ID returned by voice_synthesize or video_lipsync."},
                },
                "required": ["job_id"],
            },
            "required_scopes": ["ralfia:read"],
            "execution_node_hint": "intel-1.4",
        },
        lambda params, ctx: sms.get_job_status(job_id=params.get("job_id", "")),
    )

    # 6. media.get_result.v1
    register_fn(
        {
            "capability_id": "media.get_result.v1",
            "version": "1.0.0",
            "title": "Get media result and protected URL",
            "domain": "audiovisual_studio",
            "risk_class": "low",
            "mode": "read_only",
            "description": "Retrieves the output metadata, SHA-256 digest, local filesystem path, and protected download URL for a completed media job.",
            "keywords": [
                "media", "result", "url", "download", "wav", "mp4", "sha256", "video", "voice", "protected"
            ],
            "parameters_schema": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "Job ID of the completed media task."},
                },
                "required": ["job_id"],
            },
            "required_scopes": ["ralfia:read"],
            "execution_node_hint": "intel-1.4",
        },
        lambda params, ctx: sms.get_media_result(job_id=params.get("job_id", "")),
    )

    _REGISTERED = True
    logger.info("Audiovisual Studio capabilities successfully registered in Capability Gateway.")
