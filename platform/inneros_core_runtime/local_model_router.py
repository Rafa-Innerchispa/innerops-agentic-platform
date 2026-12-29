"""Local model inventory and routing for RalfIA.

Local-first policy:
- prefer Ollama for summaries, classification, extraction, routing and drafts
- use external runtimes only when local quality is not enough or the task is explicitly external
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from raphiia_openai import capacity_governor_vnext, mongo_store, ralfia_time
from raphiia_openai.settings import COL_AI_ROUTING_LOG, MCP_PUBLIC_URL
from inneros_core_runtime.execution_resource_guard import guard_local_inference

GPU_ROLE = os.getenv("INNEROS_GPU_ROLE", "").strip().lower()


def _env_url(name: str, default: str) -> str:
    value = os.getenv(name, default).strip() or default
    return value.rstrip("/")


def _local_node_ips() -> set[str]:
    ips: set[str] = set()
    try:
        ips.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except Exception:
        pass
    try:
        probe = subprocess.run(["hostname", "-I"], text=True, capture_output=True, timeout=2, check=False)
        ips.update((probe.stdout or "").split())
    except Exception:
        pass
    return ips


_LOCAL_IPS = _local_node_ips()
_HOSTNAME = socket.gethostname().lower()
IS_AMD_NODE = "192.168.1.5" in _LOCAL_IPS or "amd" in _HOSTNAME
IS_INTEL_NODE = "192.168.1.4" in _LOCAL_IPS or "intel" in _HOSTNAME or "ver-10" in _HOSTNAME


if IS_AMD_NODE:
    OLLAMA_URL = "http://192.168.1.4:11434"
    VLLM_URL = _env_url("VLLM_URL", "http://127.0.0.1:8000")
elif IS_INTEL_NODE:
    OLLAMA_URL = "http://127.0.0.1:11434"
    VLLM_URL = _env_url("AMD_VLLM_TUNNEL_URL", "http://127.0.0.1:18000")
elif GPU_ROLE == "vllm-primary":
    OLLAMA_URL = "http://127.0.0.1:11434"
    VLLM_URL = _env_url("VLLM_URL", "http://127.0.0.1:8000")
elif GPU_ROLE == "ollama-primary":
    OLLAMA_URL = "http://127.0.0.1:11434"
    VLLM_URL = _env_url("AMD_VLLM_TUNNEL_URL", "http://127.0.0.1:18000")
else:
    OLLAMA_URL = _env_url("OLLAMA_URL", "http://192.168.1.4:11434")
    VLLM_URL = _env_url("AMD_VLLM_TUNNEL_URL", "http://127.0.0.1:18000")
OPEN_WEBUI_URL = "http://127.0.0.1:3000"
ANYTHINGLLM_URL = "http://127.0.0.1:3001"
N8N_URL = "http://127.0.0.1:5678"
ROUTER_KEY = "local_model_router_defaults"

LOCAL_MODEL_FALLBACKS = [
    "qwen2.5:7b",
    "llama3.1:8b",
    "qwen2.5-coder:7b",
    "mistral:7b-instruct-v0.3-q4_K_M",
    "phi3.5:3.8b",
]

TASK_ALIASES = {
    "summary": "summary",
    "summarize": "summary",
    "resumen": "summary",
    "brief": "daily_brief",
    "daily_brief": "daily_brief",
    "daily brief": "daily_brief",
    "classification": "classification",
    "classify": "classification",
    "clasificar": "classification",
    "extraction": "extraction",
    "extract": "extraction",
    "extracto": "extraction",
    "reformat": "reformat",
    "format": "reformat",
    "cleanup": "reformat",
    "limpieza": "reformat",
    "draft": "draft",
    "borrador": "draft",
    "technical_report": "technical_report",
    "report": "technical_report",
    "reporte": "technical_report",
    "quote": "quote",
    "cotizacion": "quote",
    "cotizaciÃ³n": "quote",
    "quote_intro": "quote_intro",
    "intro_cotizacion": "quote_intro",
    "routing": "routing",
    "route": "routing",
    "agent_routing": "routing",
    "notes": "notes",
    "nota": "notes",
    "operational": "operational",
    "basic_ops": "operational",
    "general_chat": "operational",
    "ops": "operational",
    "no_code": "operational",
    "no-code": "operational",
    "coordination": "operational",
    "coordination_ops": "operational",
    "field_visit": "operational",
    "visit": "operational",
    "ocr": "vision_ocr",
    "vision": "vision_ocr",
    "image": "vision_ocr",
    "screenshot": "vision_ocr",
    "advanced_image": "vision_ocr",
    "research": "external_research",
    "investigation": "external_research",
    "architecture": "architecture_complex",
    "security_review": "critical_review",
    "critical_review": "critical_review",
    "code": "coding",
    "coding": "coding",
    "developer": "coding",
    "development": "coding",
    "programar": "coding",
    "programa": "coding",
    "programacion": "coding",
    "programaciÃ³n": "coding",
    "implementar": "coding",
    "implementa": "coding",
    "corrige": "coding",
    "corregir": "coding",
    "arregla": "coding",
    "arreglar": "coding",
    "crea": "coding",
    "crear": "coding",
    "bugfix": "coding",
    "bug_fix": "coding",
    "fix": "coding",
    "self_repair": "coding",
    "autoreparar": "coding",
    "autoreparacion": "coding",
    "autoreparaciÃ³n": "coding",
    "heavy_reasoning": "heavy_reasoning",
    "deep_coding": "heavy_reasoning",
    "architecture_coding": "heavy_reasoning",
}

TASK_MODEL_MAP = {
    "summary": "qwen2.5:7b",
    "classification": "qwen2.5:7b",
    "extraction": "qwen2.5:7b",
    "reformat": "llama3.1:8b",
    "draft": "qwen2.5:7b",
    "technical_report": "qwen2.5:14b-instruct-q4_K_M",
    "quote": "qwen2.5:7b",
    "quote_intro": "qwen2.5:7b",
    "routing": "phi3.5:3.8b",
    "daily_brief": "qwen2.5:7b",
    "notes": "qwen2.5:7b",
    "operational": "qwen2.5vl:7b",
    "coding": "qwen2.5-coder:7b",
    "heavy_reasoning": "qwen2.5:14b-instruct-q4_K_M",
    "vision_ocr": "llava:7b",
    "external_research": "qwen2.5:14b-instruct-q4_K_M",
    "architecture_complex": "qwen2.5:14b-instruct-q4_K_M",
    "critical_review": "qwen2.5:14b-instruct-q4_K_M",
}

LOCAL_OK_TASKS = {
    "summary",
    "classification",
    "extraction",
    "reformat",
    "draft",
    "technical_report",
    "quote",
    "quote_intro",
    "routing",
    "daily_brief",
    "notes",
    "operational",
    "coding",
    "heavy_reasoning",
}

EXTERNAL_TASKS = {
    "architecture_complex",
    "critical_review",
    "external_research",
    "vision_ocr",
    "design_premium",
    "visual_review",
    "complex_programming",
}

HIGH_RISK_PATTERNS = re.compile(
    r"(password|secret|token|api[_ -]?key|refresh[_ -]?token|private[_ -]?key|credenciales?|secreto|contrase[a-z]+|client secret)",
    re.I,
)

# Coordination / MCP / GitLab ops often mention "implementar", "fix", etc. without being coding tasks.
NO_CODE_OPS_PATTERNS = re.compile(
    r"("
    r"poll_agent_inbox|create_agent_message|get_coordination_live|bootstrap_context|"
    r"mcp_version|diagnose_mcp_session|capability_invoke|capability_search|route_mcp_tools|"
    r"project_runtime_bootstrap|dry_run|gitlab|contributorops|notion|coordination|"
    r"dev_swarm|ops_task|send_general_email|email\.send|target_agent"
    r")",
    re.I,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _http_json(url: str, *, method: str = "GET", body: dict[str, Any] | None = None, timeout: float = 5.0) -> dict[str, Any]:
    try:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = {"raw": raw}
            return {"ok": True, "status": getattr(resp, "status", 200), "data": parsed}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _http_ok(url: str, timeout: float = 4.0) -> dict[str, Any]:
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return {"ok": True, "status": getattr(resp, "status", 200), "preview": body[:400]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _service_running(container: str) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            ["docker", "inspect", container, "--format", "{{.State.Status}}"],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        status = (proc.stdout or proc.stderr or "").strip() or "unknown"
        return {"ok": status == "running", "status": status}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _docker_env(container: str) -> list[str]:
    try:
        proc = subprocess.run(
            ["docker", "inspect", container, "--format", "{{range .Config.Env}}{{println .}}{{end}}"],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    except Exception:
        return []


def _gpu_snapshot() -> dict[str, Any]:
    devices: list[dict[str, Any]] = []

    # NVIDIA (primary .4)
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used,utilization.gpu",
                "--format=csv,noheader",
            ],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if not line:
                continue
            parts = [part.strip() for part in line.split(",")]
            if len(parts) >= 4:
                devices.append(
                    {
                        "vendor": "nvidia",
                        "name": parts[0],
                        "memory_total": parts[1],
                        "memory_used": parts[2],
                        "utilization": parts[3],
                    }
                )
    except Exception:
        pass

    # AMD ROCm (ralfiia-amd .5)
    try:
        proc = subprocess.run(
            ["rocm-smi", "--showmeminfo", "vram", "--showuse"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if proc.returncode == 0 and (proc.stdout or "").strip():
            devices.append(
                {
                    "vendor": "amd",
                    "name": "ROCm GPU",
                    "report": (proc.stdout or "").strip()[:500],
                }
            )
    except Exception:
        pass

    if devices:
        return {"ok": True, "devices": devices, "available": True}

    return {"ok": False, "available": False, "devices": [], "error": "no_gpu_tools"}


def _memory_snapshot() -> dict[str, Any]:
    try:
        proc = subprocess.run(["free", "-h"], capture_output=True, text=True, timeout=4, check=False)
        return {"ok": proc.returncode == 0, "report": (proc.stdout or "").strip()}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _ollama_tags() -> dict[str, Any]:
    return _http_json(f"{OLLAMA_URL}/api/tags")


def _ollama_ps() -> dict[str, Any]:
    return _http_json(f"{OLLAMA_URL}/api/ps")


def _intel_ollama_candidate_urls() -> list[str]:
    """Intel hosts often bind Ollama on :11435 (docker) when :11434 is down."""
    ordered: list[str] = []
    for key, default in (
        ("INNEROS_INTEL_OLLAMA_URL", "http://127.0.0.1:11434"),
        ("OLLAMA_ROUTER_URL", "http://127.0.0.1:11435"),
        ("OLLAMA_URL", OLLAMA_URL),
    ):
        url = _env_url(key, default).rstrip("/")
        if url and url not in ordered:
            ordered.append(url)
    if IS_INTEL_NODE:
        return ordered
    return [_env_url("INNEROS_INTEL_OLLAMA_URL", "http://192.168.1.4:11434")]


def _resolve_live_intel_ollama_url() -> str | None:
    for url in _intel_ollama_candidate_urls():
        if _installed_ollama_models(url):
            return url
    return None


def _ollama_url_for_provider(provider_id: str | None) -> str:
    # Loopback-only Ollama instances must not be accessed through a LAN IP
    # from their own host. Cross-node access requires an explicitly configured
    # private, authenticated or access-controlled transport.
    if provider_id == "local-intel-4":
        live = _resolve_live_intel_ollama_url()
        if live:
            return live
        candidates = _intel_ollama_candidate_urls()
        return candidates[0] if candidates else OLLAMA_URL
    return OLLAMA_URL


def _vllm_url_for_provider(provider_id: str | None) -> str:
    if provider_id == "local-amd-5":
        return VLLM_URL
    return VLLM_URL


def _installed_ollama_models(ollama_url: str) -> set[str]:
    tags = _http_json(f"{ollama_url.rstrip('/')}/api/tags")
    if not tags.get("ok"):
        return set()
    models = tags.get("data", {}).get("models") or []
    names: set[str] = set()
    for item in models:
        if isinstance(item, dict):
            name = str(item.get("name") or item.get("model") or "").strip()
            if name:
                names.add(name)
    return names


def _pick_installed_ollama_model(ollama_url: str, preferred: str | None = None) -> str | None:
    available = _installed_ollama_models(ollama_url)
    if not available:
        return None
    if preferred and preferred in available:
        return preferred
    for fallback in LOCAL_MODEL_FALLBACKS:
        if fallback in available:
            return fallback
    ranked = sorted(available)
    for hint in ("qwen2.5-coder", "qwen3-coder", "qwen2.5", "deepseek-coder", "codellama", "dolphin", "starcoder"):
        for name in ranked:
            if hint in name.lower():
                return name
    return ranked[0] if ranked else None


def _ollama_chat(
    *,
    ollama_url: str,
    model: str,
    prompt: str,
    system_prompt: str,
    max_tokens: int | None,
    temperature: float,
) -> dict[str, Any]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "options": {"temperature": temperature},
    }
    if max_tokens:
        payload["options"]["num_predict"] = int(max_tokens)
    return _http_json(f"{ollama_url.rstrip('/')}/api/chat", method="POST", body=payload, timeout=180)


def _intel_ollama_fallback(
    *,
    task_type: str,
    prompt: str,
    system_prompt: str,
    max_tokens: int | None,
    temperature: float,
    fallback_reason: str,
    preferred_model: str | None = None,
) -> dict[str, Any]:
    """Single fallback hop: AMD vLLM failure → Intel/local Ollama (no cloud escalation)."""
    ollama_url = _ollama_url_for_provider("local-intel-4")
    model = _pick_installed_ollama_model(ollama_url, preferred=preferred_model)
    if not model:
        return {
            "ok": False,
            "error": "intel_ollama_no_models",
            "external_needed": False,
            "fallback_reason": fallback_reason,
            "endpoint": ollama_url,
        }
    chat = _ollama_chat(
        ollama_url=ollama_url,
        model=model,
        prompt=prompt,
        system_prompt=system_prompt,
        max_tokens=max_tokens,
        temperature=temperature,
    )
    if not chat.get("ok"):
        return {
            "ok": False,
            "error": chat.get("error") or "intel_ollama_generation_failed",
            "external_needed": False,
            "fallback_reason": fallback_reason,
            "endpoint": ollama_url,
            "selected_model": model,
        }
    data = chat.get("data") or {}
    content = (data.get("message") or {}).get("content", "")
    if not str(content).strip():
        return {
            "ok": False,
            "error": "intel_ollama_empty_response",
            "external_needed": False,
            "fallback_reason": fallback_reason,
            "selected_model": model,
        }
    log = _log_route(
        title=task_type,
        body=prompt,
        task_type=task_type,
        runtime="local_model",
        model=model,
        local_ok=True,
        external_needed=False,
        approval_required=False,
        reason=f"intel_ollama_fallback:{fallback_reason}",
        decision="executed_local_intel_ollama",
    )
    return {
        "ok": True,
        "runtime": "local_model",
        "response": content,
        "raw": data,
        "task_type": task_type,
        "selected_model": model,
        "selected_node": "intel",
        "provider_id": "local-intel-4",
        "external_needed": False,
        "fallback_silent": False,
        "fallback_reason": fallback_reason,
        "endpoint": f"{ollama_url.rstrip('/')}/api/chat",
        "routing_log": log,
        "audit_degraded": log.get("ok") is False,
    }


def _amd_vllm_fallback(
    *,
    task_type: str,
    prompt: str,
    system_prompt: str,
    max_tokens: int | None,
    temperature: float,
    fallback_reason: str,
) -> dict[str, Any]:
    """Best-effort AMD inference when the preferred Intel Ollama fails.

    Only a model actually reported by the vLLM server is selected; the
    preferred Intel model name is never sent to an unrelated vLLM backend.
    """
    endpoint = _vllm_url_for_provider("local-amd-5").rstrip("/")
    models = _http_json(f"{endpoint}/v1/models", timeout=4)
    if not models.get("ok"):
        return {"ok": False, "error": "amd_vllm_unavailable", "endpoint": endpoint, "external_needed": False}
    entries = (models.get("data") or {}).get("data") or []
    model = next(
        (str(item.get("id")) for item in entries if isinstance(item, dict) and str(item.get("id") or "").strip()),
        "",
    )
    if not model:
        return {"ok": False, "error": "amd_vllm_no_served_models", "endpoint": endpoint, "external_needed": False}
    answer = _vllm_chat(
        model=model, prompt=prompt, system_prompt=system_prompt,
        max_tokens=max_tokens, temperature=temperature, endpoint=endpoint,
    )
    if not answer.get("ok") or not str(answer.get("response") or "").strip():
        return {
            "ok": False,
            "error": answer.get("error") or "amd_vllm_empty_response",
            "endpoint": endpoint, "external_needed": False,
        }
    try:
        audit = _log_route(
            title=task_type, body=prompt, task_type=task_type, runtime="local_vllm",
            model=model, local_ok=True, external_needed=False, approval_required=False,
            reason=f"amd_vllm_fallback:{fallback_reason}", decision="executed_local_amd_vllm",
        )
    except Exception:
        audit = {"ok": False, "error": "routing_audit_unavailable", "terminal_evidence": False}
    return {
        **answer,
        "ok": True,
        "runtime": "local_vllm",
        "selected_model": model,
        "selected_node": "amd",
        "provider_id": "local-amd-5",
        "external_needed": False,
        "fallback_silent": False,
        "fallback_reason": fallback_reason,
        "routing_log": audit,
        "audit_degraded": audit.get("ok") is False,
    }


def _amd_local_ollama_fallback(
    *,
    task_type: str,
    prompt: str,
    system_prompt: str,
    max_tokens: int | None,
    temperature: float,
    fallback_reason: str,
) -> dict[str, Any]:
    """On AMD only: reserve the local Ollama server as a last inference hop."""
    if not IS_AMD_NODE:
        return {"ok": False, "error": "amd_local_ollama_requires_amd_node", "external_needed": False}
    endpoint = _env_url("INNEROS_AMD_OLLAMA_URL", "http://127.0.0.1:11434")
    model = _pick_installed_ollama_model(endpoint)
    if not model:
        return {"ok": False, "error": "amd_local_ollama_no_models", "external_needed": False}
    answer = _ollama_chat(
        ollama_url=endpoint, model=model, prompt=prompt,
        system_prompt=system_prompt, max_tokens=max_tokens, temperature=temperature,
    )
    payload = answer.get("data") or {}
    content = (payload.get("message") or {}).get("content", "")
    if not answer.get("ok") or not str(content).strip():
        return {"ok": False, "error": answer.get("error") or "amd_local_ollama_empty", "external_needed": False}
    try:
        audit = _log_route(
            title=task_type, body=prompt, task_type=task_type, runtime="local_model",
            model=model, local_ok=True, external_needed=False, approval_required=False,
            reason=f"amd_ollama_fallback:{fallback_reason}", decision="executed_local_amd_ollama",
        )
    except Exception:
        audit = {"ok": False, "error": "routing_audit_unavailable", "terminal_evidence": False}
    return {
        "ok": True, "runtime": "local_model", "response": content, "raw": payload,
        "task_type": task_type, "selected_model": model, "selected_node": "amd",
        "provider_id": "local-amd-5", "external_needed": False,
        "fallback_silent": False, "fallback_reason": fallback_reason,
        "endpoint": f"{endpoint}/api/chat", "routing_log": audit,
        "audit_degraded": audit.get("ok") is False,
    }


def _safe_local_failover(
    *,
    preferred_provider: str | None,
    task_type: str,
    prompt: str,
    system_prompt: str,
    max_tokens: int | None,
    temperature: float,
    fallback_reason: str,
    preferred_model: str | None = None,
) -> dict[str, Any]:
    """Two-way local inference failover. No external billing or hidden reroutes.

    AMD-first tasks try Intel Ollama and then AMD local Ollama.
    Intel-first tasks try AMD vLLM and then AMD local Ollama.
    This is inference continuity, not stateful service or data-plane failover.
    """
    if preferred_provider == "local-amd-5":
        candidates = [
            lambda: _intel_ollama_fallback(
                task_type=task_type, prompt=prompt, system_prompt=system_prompt,
                max_tokens=max_tokens, temperature=temperature,
                fallback_reason=fallback_reason, preferred_model=preferred_model,
            ),
            lambda: _amd_local_ollama_fallback(
                task_type=task_type, prompt=prompt, system_prompt=system_prompt,
                max_tokens=max_tokens, temperature=temperature, fallback_reason=fallback_reason,
            ),
        ]
    else:
        candidates = [
            lambda: _amd_vllm_fallback(
                task_type=task_type, prompt=prompt, system_prompt=system_prompt,
                max_tokens=max_tokens, temperature=temperature, fallback_reason=fallback_reason,
            ),
            lambda: _amd_local_ollama_fallback(
                task_type=task_type, prompt=prompt, system_prompt=system_prompt,
                max_tokens=max_tokens, temperature=temperature, fallback_reason=fallback_reason,
            ),
        ]
    failures: list[str] = []
    for attempt in candidates:
        try:
            result = attempt()
        except Exception:
            result = {"ok": False, "error": "local_failover_attempt_failed"}
        if result.get("ok") and str(result.get("response") or "").strip():
            return result
        failures.append(str(result.get("error") or "local_failover_unavailable"))
    primary_error = (
        failures[0]
        if failures and failures[0] not in {"local_failover_unavailable", "local_failover_attempt_failed"}
        else "all_local_model_routes_unavailable"
    )
    return {
        "ok": False,
        "error": primary_error,
        "failures": failures,
        "external_needed": False,
        "fallback_silent": False,
        "fallback_reason": fallback_reason,
    }


def _router_default(task_type: str) -> dict[str, Any] | None:
    # During Mongo outage keep stateless inference available using local
    # defaults; this never authorizes completion of a durable ops task.
    try:
        state_doc = mongo_store.get_coordination_state(ROUTER_KEY)
    except Exception:
        state_doc = {"ok": False}
    state = (state_doc.get("state") or {}) if state_doc.get("ok") else {}
    defaults = state.get("defaults") or {}
    if task_type == "heavy_reasoning":
        return defaults.get("heavy_reasoning") or defaults.get("coding")
    return defaults.get(task_type)


def _vllm_chat(
    *,
    model: str,
    prompt: str,
    system_prompt: str,
    max_tokens: int | None,
    temperature: float,
    endpoint: str | None = None,
) -> dict[str, Any]:
    vllm_url = (endpoint or VLLM_URL).rstrip("/")
    json_mode = "json" in prompt.lower() or "json" in system_prompt.lower()
    # El techo de salida por defecto era 3200 tokens, lo que truncaba módulos y
    # respuestas largas aunque el modelo y la VRAM pudieran dar mucho más. El
    # límite real es la ventana de contexto (32768) menos el prompt, no un número
    # fijo: se calcula por petición y se puede sobreescribir con
    # INNEROS_VLLM_MAX_OUTPUT_TOKENS.
    max_out = int(max_tokens or os.getenv("INNEROS_VLLM_MAX_OUTPUT_TOKENS", "8192"))
    try:
        approx_prompt_tokens = (len(prompt) + len(system_prompt)) // 4
        headroom = max(512, 32768 - approx_prompt_tokens - 256)
        max_out = max(256, min(max_out, headroom))
    except Exception:
        pass
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "temperature": temperature,
        "max_tokens": max_out,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    result = _http_json(f"{vllm_url}/v1/chat/completions", method="POST", body=payload, timeout=180)
    retried_without_json = False
    if not result.get("ok") and json_mode:
        payload_no_json = dict(payload)
        payload_no_json.pop("response_format", None)
        retry_res = _http_json(f"{vllm_url}/v1/chat/completions", method="POST", body=payload_no_json, timeout=180)
        if retry_res.get("ok"):
            result = retry_res
            retried_without_json = True

    if not result.get("ok"):
        return {"ok": False, "error": "vllm_unavailable", "endpoint": vllm_url, "model": model, "raw": result}
    data = result.get("data", {})
    choices = data.get("choices") or []
    content = (((choices[0] or {}).get("message") or {}).get("content") if choices else "") or ""
    res_dict: dict[str, Any] = {
        "ok": True,
        "backend": "vllm",
        "endpoint": vllm_url,
        "model": model,
        "response": content,
        "raw": data,
    }
    if json_mode:
        res_dict["json_mode_requested"] = True
    if retried_without_json:
        res_dict["retried_without_json_mode"] = True
    return res_dict


def _normalize_task(task_type: str | None, text: str) -> str:
    if task_type:
        raw = task_type.strip().lower().replace("-", "_").replace(" ", "_")
        return TASK_ALIASES.get(raw, raw)
    hay = f"{text or ''}".lower()
    if NO_CODE_OPS_PATTERNS.search(hay):
        return "operational"
    for needle, mapped in TASK_ALIASES.items():
        if needle in hay:
            return mapped
    return "summary"


def _privacy_risk(text: str) -> tuple[str, bool]:
    if HIGH_RISK_PATTERNS.search(text or ""):
        return "high", True
    if re.search(r"\b(client|cliente|technical|operational|field visit|visita|site)\b", text or "", re.I):
        return "medium", False
    return "low", False


def _configured_clients() -> dict[str, Any]:
    openwebui_env = _docker_env("open-webui")
    anythingllm_env = _docker_env("anythingllm")
    n8n_env = _docker_env("n8n")

    openwebui_ollama = any("OLLAMA_BASE_URL=" in item for item in openwebui_env)
    openwebui_openai = any("OPENAI_API_BASE_URL" in item or "OPENAI_API_BASE_URLS" in item for item in openwebui_env)
    anythingllm_ollama = any("OLLAMA" in item for item in anythingllm_env)
    n8n_llm = any(any(key in item for key in ("OPENAI", "OLLAMA", "ANTHROPIC", "GEMINI")) for item in n8n_env)

    return {
        "open_webui": {
            "running": _service_running("open-webui"),
            "configured_for_ollama": openwebui_ollama,
            "configured_for_openai": openwebui_openai,
        },
        "anythingllm": {
            "running": _service_running("anythingllm"),
            "configured_for_ollama": anythingllm_ollama,
        },
        "n8n": {
            "running": _service_running("n8n"),
            "configured_for_llm": n8n_llm,
        },
    }


def _recommendations_for_model(name: str) -> list[str]:
    lower = name.lower()
    rec = []
    if "qwen2.5:7b" in lower:
        rec = ["summary", "classification", "extraction", "draft", "daily_brief", "routing"]
    elif "qwen2.5:14b" in lower:
        rec = ["technical_report", "operational", "deep_analysis", "architecture_local"]
    elif "qwen2.5-coder" in lower or "codellama" in lower or "starcoder" in lower:
        rec = ["coding", "code_review", "refactor"]
    elif "llama3.1:8b" in lower:
        rec = ["reformat", "rewrite", "summary"]
    elif "llava" in lower:
        rec = ["vision_ocr", "image_inspection"]
    elif "phi3.5" in lower:
        rec = ["routing", "fast_classification", "short_notes"]
    elif "mistral" in lower:
        rec = ["draft", "summary", "rewrite"]
    return rec


def _pick_model(task_type: str) -> str:
    routed = _router_default(task_type)
    if routed and routed.get("model_ref"):
        return str(routed["model_ref"])
    preferred = TASK_MODEL_MAP.get(task_type)
    if not preferred:
        return LOCAL_MODEL_FALLBACKS[0]
    available = {m.get("model") or m.get("name") for m in _ollama_tags().get("data", {}).get("models", [])}
    if preferred in available:
        return preferred
    for fallback in LOCAL_MODEL_FALLBACKS:
        if fallback in available:
            return fallback
    return preferred


def _log_route(
    *,
    title: str,
    body: str,
    task_type: str,
    runtime: str,
    model: str | None,
    local_ok: bool,
    external_needed: bool,
    approval_required: bool,
    reason: str,
    decision: str,
    source: str = "local_model_router",
) -> dict[str, Any]:
    """Audit the model selection while preserving *stateless inference*.

    A Mongo outage must not turn a successful local model response into
    an apparent inference outage. The return value explicitly distinguishes
    an unpersisted inference from a durable task completion. Temporal and
    completion gates still require independent evidence.
    """
    doc = {
        "ts": _now_iso(),
        "ts_display": ralfia_time.format_log(),
        "title": title.strip(),
        "body_excerpt": (body or "")[:600],
        "task_type": task_type,
        "runtime": runtime,
        "model": model,
        "local_ok": local_ok,
        "external_needed": external_needed,
        "approval_required": approval_required,
        "reason": reason,
        "decision": decision,
        "source": source,
    }
    try:
        db = mongo_store.get_db()
        db[COL_AI_ROUTING_LOG].insert_one(doc)
        mongo_store.log_coordination(
            agent="CODEX",
            summary=f"AI route {runtime}: {task_type} -> {model or decision}",
            event="ai_route",
            project="ralfia-ai-routing",
            tool_used=source,
            metadata={
                "task_type": task_type,
                "runtime": runtime,
                "model": model,
                "local_ok": local_ok,
                "external_needed": external_needed,
                "approval_required": approval_required,
                "decision": decision,
            },
        )
        return mongo_store._serialize(doc)
    except Exception:
        return {
            "ok": False,
            "error": "routing_audit_unavailable",
            "terminal_evidence": False,
            "ts": doc["ts"],
            "task_type": task_type,
            "runtime": runtime,
            "model": model,
            "decision": decision,
        }

def list_local_models() -> dict[str, Any]:
    tags = _ollama_tags()
    ps = _ollama_ps()
    models = tags.get("data", {}).get("models", []) if tags.get("ok") else []
    loaded = {m.get("model") or m.get("name") for m in ps.get("data", {}).get("models", [])} if ps.get("ok") else set()
    clients = _configured_clients()
    gpu = _gpu_snapshot()
    items = []
    for model in models:
        name = model.get("model") or model.get("name")
        details = model.get("details") or {}
        size_bytes = int(model.get("size") or 0)
        items.append(
            {
                "name": name,
                "size_bytes": size_bytes,
                "size_gb": round(size_bytes / (1024**3), 2) if size_bytes else None,
                "parameter_size": details.get("parameter_size"),
                "quantization_level": details.get("quantization_level"),
                "family": details.get("family") or (details.get("families") or [None])[0],
                "endpoint": f"{OLLAMA_URL}/api/chat",
                "loaded": name in loaded,
                "running_backend": "GPU" if gpu.get("available") else "CPU",
                "recommended_for": _recommendations_for_model(name or ""),
                "configured_clients": [
                    client
                    for client, cfg in clients.items()
                    if (client == "open_webui" and cfg.get("configured_for_ollama"))
                    or (client == "anythingllm" and cfg.get("configured_for_ollama"))
                    or (client == "n8n" and cfg.get("configured_for_llm"))
                ],
            }
        )
    return {
        "ok": True,
        "endpoint": OLLAMA_URL,
        "loaded_models": sorted(list(loaded)),
        "configured_clients": clients,
        "gpu": gpu,
        "models": items,
        "count": len(items),
    }


def local_model_health() -> dict[str, Any]:
    ollama_tags = _http_ok(f"{OLLAMA_URL}/api/tags")
    ollama_ps = _http_ok(f"{OLLAMA_URL}/api/ps")
    vllm_models = _http_ok(f"{VLLM_URL}/v1/models")
    open_webui = {
        "container": _service_running("open-webui"),
        "port_probe": {"ok": False, "skipped": "no explicit host port mapping detected for open-webui"},
    }
    anythingllm = {
        "container": _service_running("anythingllm"),
        "port_probe": _http_ok(f"{ANYTHINGLLM_URL}/api/system/status"),
    }
    n8n = {
        "container": _service_running("n8n"),
        "port_probe": _http_ok(f"{N8N_URL}/healthz"),
    }
    gpu = _gpu_snapshot()
    memory = _memory_snapshot()
    clients = _configured_clients()
    ok = bool(ollama_tags.get("ok") or vllm_models.get("ok"))
    status = {
        "ok": ok,
        "ollama": {
            "endpoint": OLLAMA_URL,
            "api_tags": ollama_tags,
            "api_ps": ollama_ps,
            "models_loaded_now": ollama_ps.get("data", {}).get("models", []) if ollama_ps.get("ok") else [],
        },
        "vllm": {
            "endpoint": VLLM_URL,
            "api_models": vllm_models,
        },
        "open_webui": open_webui,
        "anythingllm": anythingllm,
        "n8n": n8n,
        "gpu": gpu,
        "memory": memory,
        "configured_clients": clients,
        "local_first": True,
        "ts": _now_iso(),
    }
    try:
        cpu_ratio = 0.0
        if hasattr(os, "getloadavg"):
            cpu_ratio = (os.getloadavg()[0] / max(1, os.cpu_count() or 1))
        status["capacity_governor_vnext"] = capacity_governor_vnext.classify_capacity(
            cpu_load_ratio=cpu_ratio,
            ram_used_ratio=0.0,
            vram_used_ratio=0.0,
            active_worker_count=0,
            sustained_samples=1,
        )
        if IS_INTEL_NODE:
            status["capacity_governor_vnext"]["intel_baseline"] = {
                "required_models": sorted(capacity_governor_vnext.INTEL_BASELINE_MODELS),
                "loaded_models": sorted(m.get("model") for m in capacity_governor_vnext.ollama_loaded_models() if m.get("model")),
            }
    except Exception as exc:
        status["capacity_governor_vnext"] = {"ok": False, "error": str(exc)}
    return status


def gpu_capacity_state() -> dict[str, Any]:
    """Qué puede responder ahora mismo en el nodo AMD y qué en el Intel.

    El AMD baja vLLM cuando la R9700 pasa a generar video, así que "el 30B está
    caído" y "el sistema está caído" no son lo mismo. Esta función le dice al
    router cuál es el caso para que no mande trabajo a un backend que no existe
    ni deje al usuario esperando en cola sin necesidad.
    """
    state: dict[str, Any] = {
        "amd_mode": "unknown",
        "amd_30b_available": False,
        "intel_relief_available": False,
        "intel_relief_model": None,
        "preferred_node": None,
        "reason": "",
    }
    for path in (
        os.getenv("INNEROS_RELIEF_STATE", ""),
        "/home/rlopez/data/ralfia/relief-state.json",
    ):
        if not path or not os.path.isfile(path):
            continue
        try:
            import json as _json

            with open(path, encoding="utf-8") as fh:
                data = _json.load(fh)
            state.update({k: data.get(k, v) for k, v in state.items()})
            state["relief_active"] = bool(data.get("relief_active"))
            state["routing_hint"] = data.get("routing_hint")
            # El daemon publica el campo como `relief_model`; el router lo
            # expone como `intel_relief_model`. Sin este mapeo el relevo se
            # detectaba pero nunca se sabía QUÉ modelo usar, y el router caía
            # al modelo por defecto en vez del 7B caliente del Intel.
            if not state.get("intel_relief_model"):
                state["intel_relief_model"] = data.get("relief_model") or None
            try:
                age = (
                    datetime.now(timezone.utc)
                    - datetime.fromtimestamp(os.path.getmtime(path), tz=timezone.utc)
                ).total_seconds()
            except OSError:
                age = 0.0
            state["relief_state_age_seconds"] = round(age, 1)
            stale_after = float(os.getenv("INNEROS_RELIEF_STATE_STALE_SECONDS", "900"))
            state["relief_state_stale"] = age > stale_after
            break
        except Exception:
            continue

    # El estado publicado puede estar viejo; la salud real manda, salvo señal
    # explícita del daemon de relevo (AMD en video u hint de enrutamiento).
    vllm_ok = bool(_http_ok(f"{VLLM_URL}/v1/models").get("ok"))
    intel_ok = bool(_http_ok(f"{OLLAMA_URL}/api/tags").get("ok"))
    amd_mode = str(state.get("amd_mode") or "unknown").lower()
    if state.get("relief_state_stale") and vllm_ok:
        # Archivo de relevo viejo no puede esconder un 30B que ya responde.
        amd_mode = "chat"
        state["amd_mode"] = "chat"
        state["stale_override"] = "vllm_up"
    amd_reserved_for_video = amd_mode == "video"
    amd_serves_30b = vllm_ok and not amd_reserved_for_video

    from inneros_core_runtime.host_memory import intel_memory_pressure

    pressure = intel_memory_pressure()
    relief_already = bool(state.get("relief_active"))
    under_pressure = bool(pressure.get("under_pressure"))
    # 7B ya caliente: seguir sirviendo aunque haya swap. 7B frío + presión:
    # backpressure, no precargar relevo encima de un Intel saturado.
    intel_can_take_relief = bool(intel_ok) and (relief_already or not under_pressure)

    state["amd_30b_available"] = amd_serves_30b
    state["intel_relief_available"] = intel_can_take_relief
    state["intel_memory_pressure"] = pressure

    if amd_serves_30b:
        state["preferred_node"] = "amd"
        state["reason"] = "amd_30b_healthy"
    elif intel_can_take_relief:
        state["preferred_node"] = "intel"
        if amd_reserved_for_video:
            state["reason"] = "amd_video_reserved_using_intel_relief"
        else:
            state["reason"] = "amd_busy_or_down_using_intel"
    elif intel_ok and pressure.get("under_pressure"):
        state["preferred_node"] = "amd" if amd_serves_30b else None
        state["reason"] = "intel_memory_pressure_backpressure"
    else:
        state["preferred_node"] = None
        state["reason"] = "sin_inferencia_local"
    return state


def classify_task_runtime(text: str, task_type: str | None = None) -> dict[str, Any]:
    normalized = _normalize_task(task_type, text)
    privacy_risk, privacy_flag = _privacy_risk(text)
    local_ok = normalized in LOCAL_OK_TASKS
    external_needed = normalized in EXTERNAL_TASKS
    approval_required = privacy_flag or external_needed
    reason = "local-first default"
    routed = _router_default(normalized)

    if normalized in {"architecture_complex", "critical_review"}:
        reason = "complex reasoning or review is better handled externally"
    elif normalized == "external_research":
        reason = "external research is explicitly external"
    elif normalized == "vision_ocr":
        reason = "vision/OCR can use local llava, but external may be needed if quality is insufficient"
    elif normalized in LOCAL_OK_TASKS:
        reason = "task is well suited for local runtime"

    model = _pick_model(normalized) if local_ok else None
    capacity = gpu_capacity_state()
    # Si el AMD está sirviendo video, el 30B no existe: mandar la tarea allá
    # solo produce un timeout. Se enruta al relevo del Intel, que es peor pero
    # responde, y se deja constancia para que la traza explique por qué.
    provider_id = routed.get("provider_id") if routed else ("local-intel-4" if local_ok else None)
    backend = "vllm" if routed and routed.get("provider_id") == "local-amd-5" else ("ollama" if local_ok else None)
    if local_ok and capacity.get("preferred_node") == "intel" and backend == "vllm":
        provider_id = "local-intel-4"
        backend = "ollama"
        reason = f"{reason}; amd ocupado con video, se usa relevo Intel"
        model = capacity.get("intel_relief_model") or model

    return {
        "ok": True,
        "task_type": normalized,
        "privacy_risk": privacy_risk,
        "local_ok": local_ok,
        "recommended_model": model,
        "recommended_provider": provider_id,
        "recommended_backend": backend,
        "capacity": capacity,
        "external_needed": external_needed,
        "approval_required": approval_required,
        "reason": reason,
        "route_hint": "local_model" if local_ok and not external_needed else ("human_review" if privacy_flag else "external"),
    }


def route_ai_task(title: str, body: str, task_type: str | None = None) -> dict[str, Any]:
    text = f"{title}\n{body}"
    classification = classify_task_runtime(text, task_type=task_type)
    normalized = classification["task_type"]
    privacy_risk = classification["privacy_risk"]
    local_ok = classification["local_ok"]
    external_needed = classification["external_needed"]
    approval_required = classification["approval_required"]
    local_model = classification["recommended_model"]
    provider_id = classification.get("recommended_provider")
    backend = classification.get("recommended_backend")

    if normalized == "coding" and not local_ok:
        runtime = "human_review"
        decision = "hold_for_review"
        model = None
        reason = "coding task has no local-safe route"
    elif privacy_risk == "high":
        runtime = "human_review"
        decision = "hold_for_review"
        model = None
        reason = "high privacy risk"
    elif local_ok and not external_needed:
        runtime = "local_vllm" if backend == "vllm" else "local_model"
        decision = "execute_local"
        model = local_model
        reason = classification["reason"]
    elif normalized == "vision_ocr":
        runtime = "gemini"
        decision = "execute_external"
        model = None
        reason = "vision/OCR external route preferred when local llava is not enough"
    elif normalized in {"architecture_complex", "critical_review", "design_premium", "visual_review", "complex_programming"}:
        runtime = "openai_responses_api"
        decision = "execute_external"
        model_map = {
            "design_premium": "gpt-6-luna",
            "visual_review": "gpt-6.2-sol",
            "complex_programming": "gpt-6.1-terra",
            "architecture_complex": "gpt-6.1-terra",
            "critical_review": "gpt-6.2-sol",
        }
        model = model_map.get(normalized, "gpt-4.1-mini")
        reason = f"{normalized} escalated explicitly to OpenAI Responses API ({model})"
    elif normalized == "external_research":
        runtime = "gemini"
        decision = "execute_external"
        model = None
        reason = "external research routed externally"
    else:
        runtime = "human_review" if approval_required else "local_model"
        decision = "hold_for_review" if runtime == "human_review" else "execute_local"
        model = local_model if runtime == "local_model" else None
        reason = classification["reason"]

    record = _log_route(
        title=title,
        body=body,
        task_type=normalized,
        runtime=runtime,
        model=model,
        local_ok=local_ok,
        external_needed=external_needed,
        approval_required=approval_required,
        reason=reason,
        decision=decision,
    )
    return {
        "ok": True,
        "task_type": normalized,
        "runtime": runtime,
        "decision": decision,
        "local_model": model,
        "local_ok": local_ok,
        "external_needed": external_needed,
        "approval_required": approval_required,
        "reason": reason,
        "routing_log": record,
        "provider_id": provider_id,
        "backend": backend,
        "selected_node": "amd" if provider_id == "local-amd-5" else ("intel" if provider_id == "local-intel-4" else None),
    }


def get_dev_model_selector() -> dict[str, Any]:
    """Return Dev Swarm model selector (Qwen AMD local-first + authorized OpenAI Responses models)."""
    from inneros_core_runtime.openai_responses_provider import get_budget_status, list_authorized_models

    return {
        "ok": True,
        "default_provider": "qwen_amd_local",
        "models": list_authorized_models(),
        "budget": get_budget_status(),
    }


def execute_dev_assist_with_selector(
    prompt: str,
    *,
    task_type: str = "coding",
    preferred_model: str | None = None,
    escalate: bool = False,
    max_output_tokens: int = 256,
    project: str = "dev-swarm",
    agent_id: str | None = None,
) -> dict[str, Any]:
    """Execute Dev Swarm assistance: Qwen AMD first, explicit OpenAI escalation for premium/complex tasks."""
    from inneros_core_runtime.openai_responses_provider import assist_dev

    full_prompt = prompt
    canonical_digest = None
    if agent_id:
        from inneros_core_runtime.agents.canonical_profiles import build_executor_instructions, instructions_digest

        full_prompt = f"{build_executor_instructions(agent_id)}\n\n{prompt}"
        canonical_digest = instructions_digest(agent_id)

    explicit_escalation = escalate or task_type in {"design_premium", "visual_review", "complex_programming"}
    res = assist_dev(
        full_prompt,
        project=project,
        escalate=explicit_escalation,
        openai_model=preferred_model,
        max_output_tokens=max_output_tokens,
    )
    if canonical_digest is not None:
        res["canonical_agent_id"] = agent_id
        res["instructions_sha256"] = canonical_digest
    return res


@guard_local_inference
def run_local_model(
    *,
    task_type: str,
    prompt: str,
    model: str | None = None,
    max_tokens: int | None = None,
    temperature: float = 0.2,
    preferred_node: str | None = None,
    preferred_model: str | None = None,
    fail_closed_node_routing: bool = False,
) -> dict[str, Any]:
    classification = classify_task_runtime(prompt, task_type=task_type)
    selected = model or preferred_model or classification["recommended_model"] or _pick_model(classification["task_type"])
    provider_id = classification.get("recommended_provider")
    backend = classification.get("recommended_backend")
    node_hint = str(preferred_node or "").strip().lower()
    if node_hint in {"intel", "local-intel-4"}:
        provider_id = "local-intel-4"
        backend = "ollama"
    elif node_hint in {"amd", "local-amd-5"}:
        provider_id = "local-amd-5"
        backend = "vllm"
        if not selected or ":" in str(selected):
            selected = (
                os.getenv("AMD_VLLM_DEFAULT_MODEL", "").strip()
                or "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ"
            )

    # A model name identifies its runtime. Sending a vLLM checkpoint name
    # ("Org/Model-AWQ", no colon) to Ollama, or an Ollama tag ("qwen2.5:7b",
    # has a colon) to vLLM, makes the request fail with model_not_found and the
    # caller silently falls back to whatever the other node has. That is how a
    # task that explicitly requested the 30B coder ended up answered by a 7B.
    # Reconcile the backend with the model instead of trusting the node hint.
    _sel = str(selected or "").strip()
    if _sel:
        _looks_vllm = "/" in _sel and ":" not in _sel.split("/")[-1]
        _looks_ollama = ":" in _sel and "/" not in _sel
        if _looks_vllm and backend == "ollama":
            provider_id = "local-amd-5"
            backend = "vllm"
        elif _looks_ollama and backend == "vllm":
            provider_id = "local-intel-4"
            backend = "ollama"

    # Video on AMD: the 30B is gone on purpose — preempt to Intel 7B.
    # vLLM merely unreachable: keep the existing failover (Intel Ollama, then
    # AMD local Ollama). Treating "down" as "video" skipped _intel_ollama_fallback
    # and broke the canonical fail-closed tests.
    capacity = classification.get("capacity") or gpu_capacity_state()
    prefer_intel_relief = (
        capacity.get("preferred_node") == "intel"
        and bool(capacity.get("intel_relief_available"))
    )
    amd_video_reserved = str(capacity.get("amd_mode") or "").lower() == "video" or "video" in str(
        capacity.get("reason") or ""
    )
    if backend == "vllm" and provider_id == "local-amd-5" and prefer_intel_relief:
        if fail_closed_node_routing and node_hint in {"amd", "local-amd-5"}:
            return {
                "ok": False,
                "error": "execution_node_mismatch_fail_closed",
                "fallback_silent": False,
                "fallback_reason": "amd_unavailable_fail_closed",
                "selected_node": "amd",
                "requested_node": node_hint,
                "provider_id": provider_id,
                "recommended_model": selected,
                "selected_model": selected,
                "capacity": capacity,
            }
        if amd_video_reserved:
            provider_id = "local-intel-4"
            backend = "ollama"
            if not _sel or ":" not in _sel:
                selected = capacity.get("intel_relief_model") or _pick_installed_ollama_model(OLLAMA_URL) or selected
            classification["capacity_redirect"] = "amd_busy_using_intel_relief"

    ollama_url = _ollama_url_for_provider(provider_id)
    vllm_url = _vllm_url_for_provider(provider_id)
    health = local_model_health()
    provider_health = _http_ok(f"{vllm_url}/v1/models") if backend == "vllm" and provider_id == "local-amd-5" else _http_ok(f"{ollama_url}/api/tags")
    if (
        provider_id in {"local-amd-5", "local-intel-4"}
        and not provider_health.get("ok")
    ):
        unavailable = "amd_vllm_unreachable" if provider_id == "local-amd-5" else "intel_ollama_unreachable"
        fb = _safe_local_failover(
            preferred_provider=provider_id,
            task_type=classification["task_type"],
            prompt=prompt,
            system_prompt="Responde de forma precisa y directa, sin depender de servicios externos.",
            max_tokens=max_tokens,
            temperature=temperature,
            fallback_reason=unavailable,
            preferred_model=selected,
        )
        if fb.get("ok"):
            return fb
        return {
            "ok": False,
            "error": fb.get("error") or "all_local_model_routes_unavailable",
            "endpoint": vllm_url if provider_id == "local-amd-5" else ollama_url,
            "provider_health": provider_health,
            "recommended_model": selected,
            "selected_model": selected,
            "selected_node": "amd" if provider_id == "local-amd-5" else "intel",
            "provider_id": provider_id,
            "fallback_silent": False,
            "fallback_reason": unavailable,
            "failures": fb.get("failures", []),
            "external_needed": False,
        }
    if not (health.get("ok") or provider_health.get("ok")):
        return {
            "ok": False,
            "error": "local_runtime_unavailable",
            "health": health,
            "provider_health": provider_health,
            "recommended_model": selected,
        }

    system_prompt = {
        "summary": "Resume de forma clara y breve.",
        "classification": "Devuelve una clasificacion concisa.",
        "extraction": "Extrae datos clave en formato compacto.",
        "reformat": "Reescribe y ordena el texto sin agregar relleno.",
        "draft": "Escribe un borrador interno util y breve.",
        "technical_report": "Genera un informe tecnico estructurado y util.",
        "quote": "Genera un borrador de cotizacion corto y util.",
        "quote_intro": "Redacta introduccion comercial breve para cotizacion; no informe tecnico completo.",
        "routing": "Decide ruta operativa con criterio pragmatico.",
        "daily_brief": "Genera un daily brief breve, claro y accionable.",
        "notes": "Redacta notas limpias y utiles.",
    "operational": "Analiza operacion tecnica con foco en datos y pendientes.",
    "coding": "Ayuda con codigo de forma precisa y directa. Si requiere editar repos, usa Local Execution Plane/dispatcher con rama, tests y evidencia; no finjas cambios no ejecutados.",
        "heavy_reasoning": "Razona con rigor sobre arquitectura y codigo. Devuelve resultados estructurados y evita inventar dependencias o rutas.",
    }.get(classification["task_type"], "Responde de forma breve y util.")

    if backend == "vllm" and provider_id == "local-amd-5":
        result = _vllm_chat(
            model=selected,
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            endpoint=vllm_url,
        )
        if result.get("ok"):
            result.setdefault("provider_id", "local-amd-5")
            result.setdefault("provider", "local-amd-5")
            result.setdefault("selected_node", "amd")
            return result
        if not result.get("ok"):
            fb = _safe_local_failover(
                preferred_provider="local-amd-5",
                task_type=classification["task_type"],
                prompt=prompt,
                system_prompt=system_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
                fallback_reason="amd_vllm_generation_failed",
                preferred_model=selected,
            )
            if fb.get("ok"):
                return fb
            _log_route(
                title=classification["task_type"],
                body=prompt,
                task_type=classification["task_type"],
                runtime="local_vllm",
                model=selected,
                local_ok=True,
                external_needed=False,
                approval_required=False,
                reason="vLLM execution failed; intel ollama fallback unavailable",
                decision="error",
            )
            return {
                **result,
                "task_type": classification["task_type"],
                "selected_model": selected,
                "selected_node": "amd",
                "provider_id": provider_id,
                "fallback_silent": False,
                "external_needed": False,
                "fallback_reason": "amd_vllm_generation_failed",
            }
        log = _log_route(
            title=classification["task_type"],
            body=prompt,
            task_type=classification["task_type"],
            runtime="local_vllm",
            model=selected,
            local_ok=True,
            external_needed=False,
            approval_required=False,
            reason=classification["reason"],
            decision="executed_local_vllm",
        )
        return {
            **result,
            "runtime": "local_vllm",
            "task_type": classification["task_type"],
            "selected_model": selected,
            "selected_node": "amd",
            "provider_id": provider_id,
            "fallback_silent": False,
            "routing_log": log,
            "audit_degraded": log.get("ok") is False,
        }

    resolved = _pick_installed_ollama_model(ollama_url, preferred=selected)
    if not resolved:
        fb = _safe_local_failover(
            preferred_provider=provider_id,
            task_type=classification["task_type"],
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            fallback_reason="intel_ollama_no_installed_model",
            preferred_model=selected,
        )
        if fb.get("ok"):
            return fb
        return {
            "ok": False,
            "error": "intel_ollama_no_models",
            "endpoint": ollama_url,
            "recommended_model": selected,
            "external_needed": False,
        }
    selected = resolved
    payload = {
        "model": selected,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "options": {
            "temperature": temperature,
        },
    }
    if max_tokens:
        payload["options"]["num_predict"] = int(max_tokens)

    result = _http_json(f"{ollama_url}/api/chat", method="POST", body=payload, timeout=180)
    if not result.get("ok"):
        fb = _safe_local_failover(
            preferred_provider=provider_id,
            task_type=classification["task_type"],
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            fallback_reason="intel_ollama_generation_failed",
            preferred_model=selected,
        )
        if fb.get("ok"):
            return fb
        _log_route(
            title=classification["task_type"],
            body=prompt,
            task_type=classification["task_type"],
            runtime="local_model",
            model=selected,
            local_ok=True,
            external_needed=False,
            approval_required=False,
            reason="local model execution failed",
            decision="error",
        )
        return {
            "ok": False,
            "error": result.get("error"),
            "model": selected,
            "endpoint": f"{ollama_url}/api/chat",
            "payload": payload,
        }

    data = result.get("data", {})
    content = data.get("message", {}).get("content", "")
    if not str(content).strip():
        return {
            "ok": False,
            "error": "local_ollama_empty_response",
            "model": selected,
            "endpoint": f"{ollama_url}/api/chat",
            "external_needed": False,
        }
    log = _log_route(
        title=classification["task_type"],
        body=prompt,
        task_type=classification["task_type"],
        runtime="local_model",
        model=selected,
        local_ok=True,
        external_needed=False,
        approval_required=False,
        reason=classification["reason"],
        decision="executed_local",
    )
    return {
        "ok": True,
        "runtime": "local_model",
        "model": selected,
        "endpoint": f"{ollama_url}/api/chat",
        "task_type": classification["task_type"],
        "response": content,
        "raw": data,
        "routing_log": log,
        "audit_degraded": log.get("ok") is False,
        "selected_model": selected,
        "selected_node": "intel" if provider_id == "local-intel-4" else None,
        "provider_id": provider_id,
        "fallback_silent": False,
    }


def get_ai_usage_report(limit: int = 200) -> dict[str, Any]:
    db = mongo_store.get_db()
    limit = max(1, min(int(limit), 1000))
    cursor = db[COL_AI_ROUTING_LOG].find({}).sort("ts", -1).limit(limit)
    events = [mongo_store._serialize(doc) for doc in cursor]
    runtime_counts = Counter(event.get("runtime", "unknown") for event in events)
    model_counts = Counter(event.get("model") or "none" for event in events if event.get("runtime") == "local_model")
    task_counts = Counter(event.get("task_type", "unknown") for event in events)
    local_calls = runtime_counts.get("local_model", 0)
    external_calls = runtime_counts.get("gemini", 0) + runtime_counts.get("openai", 0)
    human_review = runtime_counts.get("human_review", 0)
    estimated_savings_units = local_calls
    return {
        "ok": True,
        "ts": _now_iso(),
        "total_events": len(events),
        "runtime_counts": dict(runtime_counts),
        "task_counts": dict(task_counts),
        "model_counts": dict(model_counts),
        "local_calls": local_calls,
        "external_calls": external_calls,
        "human_review": human_review,
        "estimated_external_calls_avoided": estimated_savings_units,
        "estimated_credit_savings_units": estimated_savings_units,
        "notes": [
            "Credits saved is an estimate based on local executions vs external routing.",
            "Use the report as a control signal, not as billing truth.",
        ],
        "recent_events": events[:20],
    }


def _fallback_daily_brief(payload: dict[str, Any]) -> str:
    local = payload.get("local_model_health", {})
    report = payload.get("usage_report", {})
    summary = payload.get("coordination_summary", {})
    publish = payload.get("publish_logs", {})
    lines = [
        "# Daily Brief",
        "",
        "## Estado",
        f"- AG-25 events: {summary.get('total_events', 0)}",
        f"- Local runtime ok: {bool(local.get('ok'))}",
        f"- Local calls: {report.get('local_calls', 0)}",
        f"- External calls: {report.get('external_calls', 0)}",
        f"- Publish logs: {len(publish.get('destinations', [])) if isinstance(publish, dict) else 0}",
        "",
        "## Modelos locales",
    ]
    models = payload.get("local_models", {}).get("models", [])
    for model in models[:5]:
        lines.append(f"- {model.get('name')} ({model.get('parameter_size')}, {model.get('quantization_level')})")
    lines += [
        "",
        "## Bloqueos",
        "- Ninguno bloqueante detectado por el brief de fallback.",
        "",
        "## Siguientes pasos",
        "- Mantener local-first en resÃºmenes, clasificacion y borradores.",
        "- Dejar externo solo para arquitectura compleja, revision critica o vision/OCR duro.",
    ]
    return "\n".join(lines).strip() + "\n"


def generate_daily_brief(limit: int = 20, model: str | None = None) -> dict[str, Any]:
    from raphiia_openai import mongo_store

    coordination_summary = mongo_store.get_coordination_summary(limit=limit)
    publish_logs = mongo_store.get_publish_logs(limit=min(limit, 20))
    local_models = list_local_models()
    local_health = local_model_health()
    usage_report = get_ai_usage_report(limit=limit)

    payload = {
        "coordination_summary": coordination_summary,
        "publish_logs": publish_logs,
        "local_models": local_models,
        "local_model_health": local_health,
        "usage_report": usage_report,
    }

    prompt = json.dumps(payload, ensure_ascii=False, indent=2)
    route = route_ai_task(
        title="daily_brief",
        body="Resumir estado operativo del dia usando local-first y sin ruido.",
        task_type="daily_brief",
    )
    if route.get("runtime") == "local_model":
        result = run_local_model(
            task_type="daily_brief",
            prompt=prompt,
            model=model or route.get("local_model"),
            max_tokens=450,
            temperature=0.2,
        )
        if result.get("ok"):
            brief = result.get("response", "")
            return {
                "ok": True,
                "runtime": "local_model",
                "model": result.get("model"),
                "brief_markdown": brief,
                "payload": payload,
                "routing": route,
            }

    fallback = _fallback_daily_brief(payload)
    return {
        "ok": True,
        "runtime": route.get("runtime", "fallback"),
        "model": route.get("local_model"),
        "brief_markdown": fallback,
        "payload": payload,
        "routing": route,
        "fallback": True,
    }


def cognitive_kernel_check(objective: str, context: str | None = None) -> dict[str, Any]:
    text = f"{objective}\n{context or ''}".strip()
    classification = classify_task_runtime(text)
    if classification["privacy_risk"] == "high":
        runtime = "human_review"
        suggested_action = "hold_for_review"
    elif classification["local_ok"] and not classification["external_needed"]:
        runtime = "local_model"
        suggested_action = "run_local_model"
    elif classification["task_type"] in {"vision_ocr", "external_research"}:
        runtime = "gemini"
        suggested_action = "use_external"
    elif classification["task_type"] in {"architecture_complex", "critical_review"}:
        runtime = "openai"
        suggested_action = "use_external"
    else:
        runtime = "human_review" if classification["approval_required"] else "local_model"
        suggested_action = "review" if runtime == "human_review" else "run_local_model"
    known = {
        "what_i_know": [
            "Local Ollama is available on 11434",
            f"Recommended runtime: {runtime}",
            f"Recommended local model: {classification.get('recommended_model')}",
        ],
        "what_i_want": objective,
        "recommended_agent": runtime,
        "risks": [
            f"privacy={classification.get('privacy_risk')}",
            f"external_needed={classification.get('external_needed')}",
        ],
        "permission_required": "Rafael approval" if classification.get("approval_required") else "none",
        "suggested_action": suggested_action,
    }
    return {
        "ok": True,
        "objective": objective,
        "context": context,
        "task_type": classification["task_type"],
        "local_ok": classification["local_ok"],
        "external_needed": classification["external_needed"],
        "recommended_model": classification["recommended_model"],
        "route": {
            "runtime": runtime,
            "model": classification["recommended_model"] if runtime == "local_model" else None,
            "approval_required": classification["approval_required"],
            "reason": classification["reason"],
        },
        "kernel": known,
    }


# --- Canonical Agent Model Routing Connectors (2026-09-25) ---
AGENT_CANONICAL_MODEL_ROUTING: dict[str, dict[str, Any]] = {
    "antigravity": {
        "provider": "antigravity",
        "model": "gemini-3.7",
        "fallback_model": "gemini-2.5-pro",
        "transport": "mcp",
        "vendor": "google",
        "available_models": ["gemini-3.7", "gemini-3.7-flash-medium", "gemini-3.7-flash", "gemini-2.5-pro"],
    },
    "codex": {
        "provider": "codex",
        "model": "gpt-5.6",
        "fallback_model": "gpt-sol",
        "transport": "mcp",
        "vendor": "openai",
        "available_models": ["gpt-5.6", "gpt-sol", "gpt-4o", "o3-mini"],
    },
    "cursor": {
        "provider": "cursor",
        "model": "composer-2.5",
        "fallback_model": "cursor-fast",
        "transport": "cli",
        "vendor": "cursor",
        "available_models": ["composer-2.5", "cursor-fast", "claude-3.5-sonnet"],
    },
    "ralfia": {
        "provider": "local",
        "model": "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
        "fallback_model": "qwen2.5:7b",
        "transport": "vllm",
        "vendor": "qwen",
        "available_models": ["QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ", "qwen2.5-coder:7b", "qwen2.5:7b", "llama3.1:8b"],
    },
    "dev_swarm": {
        "provider": "local",
        "model": "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
        "fallback_model": "qwen2.5-coder:7b",
        "transport": "vllm",
        "vendor": "qwen",
        "available_models": ["QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ", "qwen2.5-coder:32b", "qwen2.5-coder:7b"],
    },
}


def route_agent_model(agent_name: str, task_type: str | None = None) -> dict[str, Any]:
    """Route an agent to its canonical pinned model and provider connector."""
    agent_clean = (agent_name or "").strip().lower()
    mapping = AGENT_CANONICAL_MODEL_ROUTING.get(agent_clean)
    if not mapping:
        return {
            "ok": True,
            "agent": agent_name,
            "provider": "local",
            "model": "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
            "fallback_model": "qwen2.5:7b",
            "transport": "vllm",
            "vendor": "qwen",
            "available_models": ["QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ", "qwen2.5:7b"],
            "is_external": False,
        }
    return {
        "ok": True,
        "agent": agent_clean,
        "provider": mapping["provider"],
        "model": mapping["model"],
        "fallback_model": mapping["fallback_model"],
        "transport": mapping["transport"],
        "vendor": mapping.get("vendor", "unknown"),
        "available_models": mapping.get("available_models", []),
        "is_external": mapping["provider"] in {"codex", "cursor", "antigravity", "meta"},
    }


# --- Model Policy & Provider Metering (ops_da50a6e23298) ---
CURSOR_DENIED_MODELS: set[str] = {"auto", "router", "grok", "grok-2", "grok-beta", "claude-2", "gpt-3.5-turbo"}
CURSOR_ALLOWED_MODELS: set[str] = {"composer-2.5", "composer-2.5-fast", "cursor-fast", "claude-3.5-sonnet"}


# Deny by substring was wrong: "auto" matched "nexus-auto" and "grok" matched
# any future "grok-*" vendor alias, so a legitimate provider became unusable and
# InnerOS kept silently falling back to Composer. Exact names deny exactly those
# models; prefixes deny whole families on purpose.
CURSOR_DENIED_PREFIXES: tuple[str, ...] = ("grok", "cursor-auto", "cursor-router")


def _cursor_model_denied(name: str) -> bool:
    if name in CURSOR_DENIED_MODELS:
        return True
    return any(name.startswith(prefix) for prefix in CURSOR_DENIED_PREFIXES)


def validate_cursor_model(model_name: str) -> dict[str, Any]:
    """Enforce Cursor policy: NEVER use Auto/Router and NEVER use Grok models."""
    name = (model_name or "").strip().lower()
    if _cursor_model_denied(name):
        return {
            "ok": False,
            "error": "BLOCK_MODEL_POLICY: Cursor model denied by policy (Auto/Router/Grok are forbidden)",
            "model": model_name,
            "allowed_models": sorted(list(CURSOR_ALLOWED_MODELS)),
        }
    return {"ok": True, "model": model_name, "pinned_variant": os.getenv("CURSOR_OPS_PINNED_MODEL", "composer-2.5-fast").strip()}


def get_model_policy_status() -> dict[str, Any]:
    """Return model policy status surface showing desired/allowed/denied models and credit safety caps."""
    return {
        "ok": True,
        "ts": _now_iso(),
        "providers": {
            "cursor": {
                "desired_model": "composer-2.5-fast",
                "fallback_model": "composer-2.5",
                "allowed_models": sorted(list(CURSOR_ALLOWED_MODELS)),
                "denied_models": sorted(list(CURSOR_DENIED_MODELS)),
                "chargeable_default": True,
                "fast_mode": True,
            },
            "codex": {
                "desired_model": "gpt-5.6-terra",
                "fallback_model": "gpt-5.6-terra",
                "reasoning_effort": "low",
                "allowed_models": ["gpt-5.6-terra", "gpt-5.6-sol", "gpt-5.6", "gpt-4o", "o3-mini"],
                "denied_models": ["gpt-3.5-turbo", "davinci"],
                "chargeable_default": True,
            },
            "antigravity": {
                "desired_model": "gemini-3.7-flash-medium",
                "fallback_model": "gemini-3.7-flash",
                "allowed_models": ["gemini-3.7-flash-medium", "gemini-3.7-flash", "gemini-3.7", "gemini-2.5-pro"],
                "transport": "mcp",
                "truthful_execution_mode": "labeled_per_run",
            },
            "local_dev_swarm": {
                "desired_model": "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
                "fallback_model": "qwen2.5-coder:7b",
                "chargeable": False,
                "node": "local-amd-5",
            },
        },
        "credit_safety_caps": {
            "codex": {"daily": 3, "monthly": 30},
            "cursor": {"daily": 5, "monthly": 50},
            "antigravity": {"daily": 50, "monthly": 500},
        },
    }
