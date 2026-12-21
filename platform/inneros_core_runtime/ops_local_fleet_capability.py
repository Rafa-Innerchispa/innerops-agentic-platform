"""Read-only snapshot of local Intel/AMD model capacity for owner + ChatGPT planning."""

from __future__ import annotations

import json
import os
import socket
import urllib.request
from typing import Any


def _probe_json(url: str, timeout: float = 2.5) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return {"ok": True, "data": json.loads(resp.read().decode("utf-8", errors="replace"))}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


def get_local_fleet_capability_report() -> dict[str, Any]:
    """What is running now and how to use it without wasting GPUs or IDE credits."""
    vllm_url = os.getenv("AMD_VLLM_TUNNEL_URL", "http://127.0.0.1:18000").rstrip("/")
    ollama_url = os.getenv("INTEL_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    vllm = _probe_json(f"{vllm_url}/v1/models")
    ollama = _probe_json(f"{ollama_url}/api/tags")
    amd_models = []
    if vllm.get("ok"):
        amd_models = [m.get("id") for m in (vllm.get("data") or {}).get("data", []) if m.get("id")]
    intel_models = []
    if ollama.get("ok"):
        intel_models = [m.get("name") for m in (ollama.get("data") or {}).get("models", []) if m.get("name")]

    hostname = socket.gethostname()
    roles: list[dict[str, Any]] = []

    if amd_models:
        primary = amd_models[0]
        roles.append(
            {
                "node": "amd",
                "host_hint": "192.168.1.5 / local-amd-5",
                "primary_model": primary,
                "best_for": [
                    "Python/backend coding",
                    "adapters y tests acotados",
                    "Dev Swarm migajitas con spec escrito",
                ],
                "weak_for": ["UI pulida", "video/render", "investigar SDK sin docs en repo"],
                "offline_note": "Sin internet sigue codificando; no inventa APIs de fabricantes nuevas.",
            }
        )
    if intel_models:
        roles.append(
            {
                "node": "intel",
                "host_hint": "192.168.1.4 / local-intel-4",
                "models": intel_models[:8],
                "best_for": [
                    "chat local barato (modelos 7B–14B)",
                    "OCR/vision ligero si hay llava",
                    "orquestación Ollama cuando AMD está busy",
                ],
                "weak_for": ["mismo throughput coder que Qwen30B en vLLM"],
            }
        )
    if not intel_models and hostname:
        roles.append(
            {
                "node": "intel",
                "status": "ollama_empty_or_unreachable",
                "recommendation": "Instalar en 1.4: qwen2.5:14b o qwen2.5:7b para conversación offline barata.",
            }
        )

    return {
        "ok": True,
        "hostname": hostname,
        "amd_vllm": {"url": vllm_url, "reachable": vllm.get("ok"), "models": amd_models},
        "intel_ollama": {"url": ollama_url, "reachable": ollama.get("ok"), "models": intel_models},
        "roles": roles,
        "strategy": {
            "chatgpt_mobile": "Planifica y empaqueta context_bundle; lee list_funding_opportunities_inbox.",
            "ide_tier_B": "Antigravity/Cursor/Codex para integraciones nuevas y UI.",
            "local_tier_C": "Qwen AMD con checklist; no one-shot monolitos.",
            "bigger_model_myth": "Más parámetros = mejor razonamiento/código; NO trae manuales Hikvision ni reemplaza internet para SDKs nuevos.",
            "resilience": "Resumen de proyecto en InnerOS + modelos locales para seguir si cae internet; investigación SDK requiere docs cacheadas en repo.",
        },
    }