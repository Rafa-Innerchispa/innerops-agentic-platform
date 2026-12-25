"""InnerOS Audiovisual Studio & Media Service.

Governs local voice synthesis (XTTS-v2, Piper, Edge-TTS), transcription (Whisper),
and facial synchronization (Wav2Lip-GAN) on dedicated hardware (NVIDIA RTX 3060 on Intel 1.4).
Enforces asynchronous job execution, resource bounding, authentication, and origin evidence.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_DEFAULT_HOME = Path.home()
DATA_ROOT = Path(os.getenv("INNEROS_STUDIO_DATA_ROOT", str(_DEFAULT_HOME / "data" / "ralfia")))
JOBS_DIR = DATA_ROOT / "studio_jobs"
OUTPUT_DIR = DATA_ROOT / "studio_outputs"
VOICE_MODELS_DIR = DATA_ROOT / "voice_models"
LIPSYNC_DIR = DATA_ROOT / "lipsync_engine"
COMFYUI_PYTHON = Path(os.getenv("INNEROS_COMFYUI_PYTHON", str(_DEFAULT_HOME / "apps" / "comfyui-venv" / "bin" / "python")))
PIPER_BIN = Path(os.getenv("INNEROS_PIPER_BIN", str(_DEFAULT_HOME / "data" / "piper" / "piper")))
PIPER_MODEL = Path(os.getenv("INNEROS_PIPER_MODEL", str(_DEFAULT_HOME / "data" / "piper" / "voices" / "es_ES-sharvard-medium.onnx")))

for _dir in (JOBS_DIR, OUTPUT_DIR):
    try:
        _dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.debug("Deferring studio media dir creation for %s", _dir)

_job_lock = threading.Lock()
_jobs_memory: Dict[str, Dict[str, Any]] = {}
_gpu_semaphore = threading.Semaphore(1)


def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _save_job(job_id: str, data: Dict[str, Any]) -> None:
    with _job_lock:
        _jobs_memory[job_id] = data
        job_file = JOBS_DIR / f"{job_id}.json"
        job_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _get_job(job_id: str) -> Optional[Dict[str, Any]]:
    with _job_lock:
        if job_id in _jobs_memory:
            return _jobs_memory[job_id]
        job_file = JOBS_DIR / f"{job_id}.json"
        if job_file.exists():
            try:
                data = json.loads(job_file.read_text(encoding="utf-8"))
                _jobs_memory[job_id] = data
                return data
            except Exception:
                return None
    return None


def list_studio_models() -> Dict[str, Any]:
    """Returns available local audiovisual models, their hardware node, and status."""
    return {
        "ok": True,
        "hardware_primary": {
            "node": "intel-1.4 (ralphi-ia-ver-10)",
            "gpu": "NVIDIA GeForce RTX 3060 (12GB VRAM)",
            "driver": "595.99.02 / CUDA 13.2",
            "runtime": "PyTorch 2.6.0+cu124",
        },
        "voice_synthesis_models": [
            {
                "id": "xtts:rafael",
                "name": "Coqui XTTS-v2 (Perfil Autorizado Rafael)",
                "type": "voice_clone",
                "weights_path": "/home/rlopez/data/ralfia/tts_cache/tts/tts/tts_models--multilingual--multi-dataset--xtts_v2",
                "status": "ready",
                "hardware": "NVIDIA RTX 3060 CUDA",
                "languages": ["es", "en", "de", "fr", "it", "pt"],
            },
            {
                "id": "piper:es_ES-sharvard-medium",
                "name": "Piper Neural TTS (es_ES)",
                "type": "onnx_fast_cpu",
                "weights_path": str(PIPER_MODEL),
                "status": "ready",
                "hardware": "Intel CPU (Zero VRAM)",
                "languages": ["es"],
            },
            {
                "id": "edge-tts:es-EC-LuisNeural",
                "name": "Edge TTS Neutral/Ecuadorian (Luis)",
                "type": "neural_benchmark",
                "status": "ready",
                "hardware": "Cloud Bridge",
                "languages": ["es-EC", "es-ES"],
            },
        ],
        "speech_recognition_models": [
            {
                "id": "whisper:docker-port-9001",
                "name": "OpenAI Whisper ASR",
                "endpoint": "http://127.0.0.1:9001/asr",
                "status": "ready",
                "hardware": "Intel Docker Service",
            }
        ],
        "video_lipsync_models": [
            {
                "id": "wav2lip:gan",
                "name": "Wav2Lip-GAN Face Sync",
                "weights_path": "/home/rlopez/data/ralfia/lipsync_engine/checkpoints/wav2lip_gan.pth",
                "status": "ready",
                "hardware": "NVIDIA RTX 3060 CUDA",
                "max_duration_seconds": 60,
            }
        ],
    }


def synthesize_speech(
    text: str,
    voice_id: str = "xtts:rafael",
    language: str = "es",
    async_job: bool = True,
) -> Dict[str, Any]:
    """Generates speech via authorized voice model (XTTS-v2, Piper, or Edge-TTS)."""
    text = (text or "").strip()
    if not text:
        return {"ok": False, "error": "Texto vacío"}
    if len(text) > 2000:
        return {"ok": False, "error": "Texto excede el límite máximo de 2000 caracteres"}

    job_id = f"voice_{uuid.uuid4().hex[:12]}"
    out_file = OUTPUT_DIR / f"{job_id}.wav"

    job_record = {
        "job_id": job_id,
        "type": "voice.synthesize",
        "voice_id": voice_id,
        "language": language,
        "text_chars": len(text),
        "status": "pending",
        "progress_pct": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "node": "intel-1.4:rtx3060",
    }
    _save_job(job_id, job_record)

    def _execute():
        job_record["status"] = "running"
        job_record["progress_pct"] = 10
        _save_job(job_id, job_record)
        t0 = time.time()
        try:
            if voice_id == "xtts:rafael":
                with _gpu_semaphore:
                    # Run XTTS-v2 inference on RTX 3060
                    script = f"""
import os, time
from pathlib import Path
import torch
_orig = torch.load
def _load(*args, **kwargs):
    if 'weights_only' not in kwargs:
        kwargs['weights_only'] = False
    return _orig(*args, **kwargs)
torch.load = _load

from TTS.tts.configs.xtts_config import XttsConfig
from TTS.tts.models.xtts import Xtts
import torchaudio

model_dir = Path('/home/rlopez/data/ralfia/tts_cache/tts/tts/tts_models--multilingual--multi-dataset--xtts_v2')
config = XttsConfig()
config.load_json(str(model_dir / 'config.json'))
model = Xtts.init_from_config(config)
model.load_checkpoint(config, checkpoint_path=str(model_dir / 'model.pth'), vocab_path=str(model_dir / 'vocab.json'), speaker_file_path=str(model_dir / 'speakers_xtts.pth'), use_deepspeed=False)
model.to('cuda')

refs = [
    '/home/rlopez/data/ralfia/voice_models/rafael_xtts/refs/ref_00.wav',
    '/home/rlopez/data/ralfia/voice_models/rafael_xtts/refs/ref_01.wav',
    '/home/rlopez/data/ralfia/voice_models/rafael_xtts/refs/ref_02.wav',
]
gpt_cond_latent, speaker_embedding = model.get_conditioning_latents(audio_path=refs)

out = model.inference(
    text={json.dumps(text)},
    language={json.dumps(language)},
    gpt_cond_latent=gpt_cond_latent,
    speaker_embedding=speaker_embedding,
    temperature=0.75,
    length_penalty=1.0,
    repetition_penalty=2.0,
    top_k=50,
    top_p=0.85
)
torchaudio.save('{str(out_file)}', torch.tensor(out['wav']).unsqueeze(0), 24000)
"""
                    proc = subprocess.run(
                        [str(COMFYUI_PYTHON), "-c", script],
                        capture_output=True,
                        text=True,
                        timeout=120,
                    )
                    if proc.returncode != 0:
                        raise RuntimeError(f"XTTS failure: {proc.stderr[-500:]}")

            elif voice_id.startswith("piper"):
                cmd = [str(PIPER_BIN), "--model", str(PIPER_MODEL), "--output_file", str(out_file)]
                subprocess.run(cmd, input=text.encode("utf-8"), check=True, timeout=30)

            elif voice_id.startswith("edge-tts"):
                tmp_mp3 = OUTPUT_DIR / f"{job_id}.mp3"
                voice_name = "es-EC-LuisNeural"
                subprocess.run(
                    [
                        "/home/rlopez/inneros/inneros_core/platform/venv/bin/edge-tts",
                        "--voice", voice_name,
                        "--text", text,
                        "--write-media", str(tmp_mp3)
                    ],
                    check=True,
                    timeout=30
                )
                subprocess.run(
                    ["ffmpeg", "-y", "-i", str(tmp_mp3), "-ar", "24000", "-ac", "1", str(out_file)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL
                )
                tmp_mp3.unlink(missing_ok=True)
            else:
                raise ValueError(f"Modelo no soportado: {voice_id}")

            elapsed = round(time.time() - t0, 3)
            sha = _compute_sha256(out_file)
            size = out_file.stat().st_size

            job_record.update({
                "status": "completed",
                "progress_pct": 100,
                "elapsed_seconds": elapsed,
                "output_file": str(out_file),
                "file_size_bytes": size,
                "sha256": sha,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            })
            _save_job(job_id, job_record)
        except Exception as exc:
            logger.exception("Synthesis error for job %s", job_id)
            job_record.update({
                "status": "failed",
                "error": str(exc),
                "completed_at": datetime.now(timezone.utc).isoformat(),
            })
            _save_job(job_id, job_record)

    if async_job:
        t = threading.Thread(target=_execute, daemon=True)
        t.start()
        return {"ok": True, "job_id": job_id, "status": "pending", "output_path": str(out_file)}
    else:
        _execute()
        return job_record


def execute_lipsync(
    face_video_path: str,
    audio_path: str,
    async_job: bool = True,
    pads: List[int] = [0, 10, 0, 0],
) -> Dict[str, Any]:
    """Generates facial lip-sync video using Wav2Lip-GAN on RTX 3060."""
    v_path = Path(face_video_path)
    a_path = Path(audio_path)

    if not v_path.is_file():
        return {"ok": False, "error": f"Video source not found: {face_video_path}"}
    if not a_path.is_file():
        return {"ok": False, "error": f"Audio source not found: {audio_path}"}

    job_id = f"lipsync_{uuid.uuid4().hex[:12]}"
    out_file = OUTPUT_DIR / f"{job_id}.mp4"

    job_record = {
        "job_id": job_id,
        "type": "video.lipsync",
        "face_source": str(v_path),
        "audio_source": str(a_path),
        "status": "pending",
        "progress_pct": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "node": "intel-1.4:rtx3060",
    }
    _save_job(job_id, job_record)

    def _execute():
        job_record["status"] = "running"
        job_record["progress_pct"] = 10
        _save_job(job_id, job_record)
        t0 = time.time()
        try:
            with _gpu_semaphore:
                cmd = [
                    str(COMFYUI_PYTHON),
                    str(LIPSYNC_DIR / "inference.py"),
                    "--checkpoint_path", str(LIPSYNC_DIR / "checkpoints/wav2lip_gan.pth"),
                    "--face", str(v_path),
                    "--audio", str(a_path),
                    "--outfile", str(out_file),
                    "--pads", *[str(x) for x in pads],
                    "--resize_factor", "1",
                ]
                proc = subprocess.run(
                    cmd,
                    cwd=str(LIPSYNC_DIR),
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                if proc.returncode != 0:
                    raise RuntimeError(f"Wav2Lip error: {proc.stderr[-600:]}")

            elapsed = round(time.time() - t0, 3)
            sha = _compute_sha256(out_file)
            size = out_file.stat().st_size

            job_record.update({
                "status": "completed",
                "progress_pct": 100,
                "elapsed_seconds": elapsed,
                "output_file": str(out_file),
                "file_size_bytes": size,
                "sha256": sha,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            })
            _save_job(job_id, job_record)
        except Exception as exc:
            logger.exception("Lipsync error for job %s", job_id)
            job_record.update({
                "status": "failed",
                "error": str(exc),
                "completed_at": datetime.now(timezone.utc).isoformat(),
            })
            _save_job(job_id, job_record)

    if async_job:
        t = threading.Thread(target=_execute, daemon=True)
        t.start()
        return {"ok": True, "job_id": job_id, "status": "pending", "output_path": str(out_file)}
    else:
        _execute()
        return job_record


def voice_clone_authorized(
    text: str,
    language: str = "es",
    async_job: bool = True,
) -> Dict[str, Any]:
    """Generates speech using Rafael's authorized voice clone profile in XTTS-v2."""
    return synthesize_speech(
        text=text,
        voice_id="xtts:rafael",
        language=language,
        async_job=async_job,
    )


def get_job_status(job_id: str) -> Dict[str, Any]:
    job = _get_job(job_id)
    if not job:
        return {"ok": False, "error": f"Job {job_id} not found"}
    return {"ok": True, "job": job}


def get_media_result(job_id: str) -> Dict[str, Any]:
    job = _get_job(job_id)
    if not job:
        # Universal Artifact Delivery: media.get_result.v1 must also recover
        # CreatorCore video/Wan jobs (and other registered artifacts) by job_id,
        # not only the legacy studio_jobs voice/lipsync records.
        try:
            from inneros_core_runtime import universal_artifacts as ua

            art = ua.get_artifact(job_id=job_id, tenant_id=ua.DEFAULT_TENANT_ID, ttl_sec=ua.DEFAULT_TTL_SEC)
            if art.get("ok"):
                return {
                    "ok": True,
                    "job_id": job_id,
                    "artifact_id": art.get("artifact_id"),
                    "status": "finished",
                    "filename": art.get("filename"),
                    "mime": art.get("mime_type"),
                    "mime_type": art.get("mime_type"),
                    "size_bytes": art.get("size_bytes"),
                    "file_size_bytes": art.get("size_bytes"),
                    "sha256": art.get("sha256"),
                    "download_url": art.get("download_url"),
                    "playback_url": art.get("playback_url"),
                    "preview_url": art.get("preview_url"),
                    "expires_at": art.get("expires_at"),
                    "authentication_required": True,
                    "source": "universal_artifacts",
                    "preview_mode": art.get("preview_mode"),
                }
        except Exception as exc:  # keep legacy contract even if registry unavailable
            logger.warning("media_result_universal_artifact_fallback_failed job=%s error=%s", job_id, type(exc).__name__)
        return {"ok": False, "error": f"Job {job_id} not found"}
    if job.get("status") != "completed":
        return {"ok": False, "status": job.get("status"), "message": "Job not finished yet or failed"}
    
    out_file = Path(job.get("output_file") or "")
    fname = out_file.name if out_file else f"{job_id}.bin"
    protected_url = f"https://archivos.pcdoctor.ai/files/data/ralfia/studio_outputs/{fname}"
    
    return {
        "ok": True,
        "job_id": job_id,
        "type": job.get("type"),
        "output_file": str(out_file),
        "protected_url": protected_url,
        "file_size_bytes": job.get("file_size_bytes"),
        "sha256": job.get("sha256"),
        "elapsed_seconds": job.get("elapsed_seconds"),
        "node": job.get("node"),
        "completed_at": job.get("completed_at"),
    }
