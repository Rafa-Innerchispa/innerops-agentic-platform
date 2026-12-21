#!/usr/bin/env python3
"""Mantiene inferencia disponible mientras la GPU del AMD está ocupada con video.

El problema que resuelve: cuando `gpu_switch.py` baja vLLM para que la R9700
genere video, el 30B desaparece y cualquier agente que pida chat se queda
esperando en cola hasta que termine el episodio. Eso no es un fallo de
capacidad, es un fallo de enrutamiento: el Intel tiene una RTX 3060 con 12 GB
y modelos ya descargados que pueden responder consultas de clasificación,
resumen, extracción y borradores mientras el AMD hace el trabajo pesado.

Este demonio cierra ese hueco sin intervención:

- Sondea el modo de la GPU del AMD cada `POLL_SEC`.
- Si el AMD entra en `video` (o se cae), precarga el modelo de relevo en Intel
  para que la primera petición no pague los 20-40 s de carga.
- Publica el estado en Redis/Mongo para que el router sepa a quién mandar.
- Cuando el AMD vuelve a `chat`, libera el modelo de relevo y devuelve el
  tráfico al 30B, que es mejor.

No sustituye al router: le dice la verdad sobre qué backend está vivo. La
decisión de qué modelo usar sigue siendo del router, aquí solo se garantiza
que haya uno listo.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

AMD_HOST = os.environ.get("INNEROS_AMD_HOST", "100.72.153.124")
AMD_USER = os.environ.get("INNEROS_AMD_USER", "rlopez")
INTEL_OLLAMA = os.environ.get("INNEROS_INTEL_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
POLL_SEC = float(os.environ.get("INNEROS_RELIEF_POLL_SEC", "15"))

# El relevo por defecto: 7B entra holgado en los 12 GB del Intel y responde en
# ~1-3 s. El 14B da mejor calidad pero deja la tarjeta sin margen para ComfyUI
# local, así que solo se usa si el operador lo pide explícitamente.
RELIEF_MODEL = os.environ.get("INNEROS_RELIEF_MODEL", "qwen2.5-coder:7b")
RELIEF_KEEP_ALIVE = os.environ.get("INNEROS_RELIEF_KEEP_ALIVE", "30m")

STATE_FILE = Path(os.environ.get("INNEROS_RELIEF_STATE", "/home/rlopez/data/ralfia/relief-state.json"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s relief %(message)s")
log = logging.getLogger("relief")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get(url: str, timeout: float = 6.0) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def _post(url: str, body: dict[str, Any], timeout: float = 120.0) -> dict[str, Any] | None:
    try:
        req = urllib.request.Request(
            url, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception as exc:
        log.debug("POST %s: %s", url, exc)
        return None


# --------------------------------------------------------------------------
# Estado del AMD
# --------------------------------------------------------------------------

def amd_gpu_mode() -> str:
    """Modo real de la GPU del AMD, leído en el nodo (no del archivo local).

    Se pregunta por SSH en vez de leer un archivo compartido porque el archivo
    puede estar viejo si el nodo reinició: lo que importa es si el 30B responde.
    """
    # Camino rápido: si vLLM responde por el túnel, el AMD está en chat.
    for probe in (
        os.environ.get("AMD_VLLM_TUNNEL_URL", ""),
        "http://127.0.0.1:18000",
        "http://192.168.1.5:8000",
    ):
        if probe and (_get(f"{probe.rstrip('/')}/v1/models", timeout=3) or {}).get("data"):
            return "chat"

    try:
        r = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
             f"{AMD_USER}@{AMD_HOST}",
             "cat /home/rlopez/data/ralfia/gpu-mode.json 2>/dev/null"],
            capture_output=True, text=True, timeout=25)
        if r.returncode == 0 and r.stdout.strip():
            return str(json.loads(r.stdout).get("mode") or "unknown")
    except Exception as exc:
        log.debug("ssh amd: %s", exc)
    return "unreachable"


# --------------------------------------------------------------------------
# Relevo en Intel
# --------------------------------------------------------------------------

def intel_loaded() -> list[str]:
    data = _get(f"{INTEL_OLLAMA}/api/ps") or {}
    return [m.get("name", "") for m in data.get("models", []) if m.get("name")]


def intel_has_model(name: str) -> bool:
    data = _get(f"{INTEL_OLLAMA}/api/tags") or {}
    return any((m.get("name") or "") == name for m in data.get("models", []))


def preload_relief() -> bool:
    """Carga el modelo de relevo en VRAM antes de que haga falta.

    Sin esto, la primera petición que llegue durante un video espera la carga
    completa (~20-40 s) y el agente que la pidió cree que el sistema está caído.
    """
    if not intel_has_model(RELIEF_MODEL):
        log.warning("modelo de relevo %s no está descargado en Intel", RELIEF_MODEL)
        return False
    if RELIEF_MODEL in intel_loaded():
        return True
    log.info("precargando relevo %s en Intel (la primera vez tarda ~2 min)", RELIEF_MODEL)
    res = _post(f"{INTEL_OLLAMA}/api/generate",
                {"model": RELIEF_MODEL, "prompt": "ok", "stream": False,
                 "keep_alive": RELIEF_KEEP_ALIVE, "options": {"num_predict": 1}},
                timeout=600)
    ok = res is not None
    log.info("relevo precargado" if ok else "no se pudo precargar el relevo")
    return ok


def release_relief() -> None:
    """Suelta el modelo del Intel cuando el AMD vuelve, para no gastar VRAM."""
    loaded = intel_loaded()
    if RELIEF_MODEL not in loaded:
        return
    log.info("AMD volvió a chat; liberando %s en Intel", RELIEF_MODEL)
    _post(f"{INTEL_OLLAMA}/api/generate",
          {"model": RELIEF_MODEL, "prompt": "", "keep_alive": 0}, timeout=60)


# --------------------------------------------------------------------------
# Publicación de estado
# --------------------------------------------------------------------------

def publish(state: dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)
    try:
        import sys

        sys.path.insert(0, "/home/rlopez/inneros/inneros_core/platform")
        from inneros_core_runtime import mongo_store  # type: ignore

        mongo_store.get_db()["inference_relief_state"].replace_one(
            {"_id": "relief"}, {"_id": "relief", **state}, upsert=True)
    except Exception:
        pass


def loop() -> int:
    log.info("vigilando AMD cada %ss (relevo: %s)", POLL_SEC, RELIEF_MODEL)
    last_amd = None
    relief_active = False

    # Precargar al arrancar, no cuando ya hace falta. La primera carga del 7B
    # en frío mide ~109 s (inicialización de CUDA + pesos), y ese es justo el
    # tiempo que el usuario pasaría mirando una cola si el video empieza antes.
    # Cargarlo ahora cuesta VRAM idle y ahorra la espera cuando importa.
    try:
        if preload_relief():
            log.info("relevo caliente desde el arranque")
            relief_active = True
    except Exception as exc:  # noqa: BLE001
        log.warning("precarga inicial falló: %s", exc)

    while True:
        try:
            amd = amd_gpu_mode()
            needs_relief = amd in {"video", "idle", "unreachable", "unknown"}

            # Verificación REAL en cada ciclo: no confiar en `relief_active` ni
            # en el archivo de estado. Si el modelo se descargó (Ollama reinició,
            # el capacity governor lo expulsó, se agotó keep_alive), hay que
            # detectarlo y recuperarlo aunque la variable diga True.
            loaded_now = intel_loaded()
            real_loaded = RELIEF_MODEL in loaded_now
            if real_loaded and not relief_active:
                log.info("relevo %s detectado cargado en Intel (reconciliado)", RELIEF_MODEL)
            elif not real_loaded and relief_active:
                log.warning("relevo %s se descargó mientras estaba marcado activo; recuperando",
                            RELIEF_MODEL)
            relief_active = real_loaded

            if amd != last_amd:
                log.info("AMD está en %s%s", amd,
                         " → relevo Intel al frente" if needs_relief else " → 30B disponible")
                last_amd = amd

            # Auto-recuperación: el relevo debe estar caliente siempre, no solo
            # cuando el AMD está en video. Si Ollama lo descargó (reinicio,
            # keep_alive vencido, governor) se vuelve a precargar aquí mismo.
            # El Intel tiene 12 GB para el 7B (4.7 GB) + visión sin pelear.
            if not relief_active:
                relief_active = preload_relief()

            publish({
                "at": _now(),
                "amd_mode": amd,
                "relief_active": relief_active,
                "relief_model": RELIEF_MODEL if relief_active else None,
                "intel_ollama": INTEL_OLLAMA,
                "intel_loaded": loaded_now,
                "relief_verified_at": _now(),
                "routing_hint": (
                    "usar_intel_relevo" if needs_relief else "usar_amd_30b"
                ),
            })
        except KeyboardInterrupt:
            return 0
        except Exception as exc:  # noqa: BLE001
            log.warning("ciclo falló: %s: %s", type(exc).__name__, exc)
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    raise SystemExit(loop())
