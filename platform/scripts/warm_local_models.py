#!/usr/bin/env python3
"""Deja los modelos de relevo cargados en el Intel apenas arranca Ollama.

Por qué existe esto: la primera generación del 7B en frío tarda ~109 s en el
Intel, no por disco (8.6 GB/s) ni por CPU (8 cores), sino por la inicialización
de CUDA y la captura de buffers. Si el AMD entra en modo video antes de que
alguien haya usado el modelo, la primera petición real paga esos 109 s y el
agente que la pidió concluye que el sistema está caído.

Cargar el modelo al arrancar mueve ese costo a un momento donde nadie espera.
Es VRAM idle en una tarjeta que de otro modo está vacía: 4.7 GB de 12 GB.

Idempotente: si el modelo ya está cargado no hace nada. Si Ollama no responde
todavía, reintenta con backoff en lugar de fallar y dejar el sistema frío.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

OLLAMA = os.environ.get("INNEROS_INTEL_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
MODELS = [m.strip() for m in os.environ.get(
    "INNEROS_WARM_MODELS", "qwen2.5-coder:7b").split(",") if m.strip()]
KEEP_ALIVE = os.environ.get("INNEROS_RELIEF_KEEP_ALIVE", "24h")
RETRIES = int(os.environ.get("INNEROS_WARM_RETRIES", "12"))


def _post(path: str, body: dict, timeout: float = 600.0) -> dict | None:
    try:
        req = urllib.request.Request(
            f"{OLLAMA}{path}", data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception as exc:
        print(f"  {path}: {type(exc).__name__}: {exc}", flush=True)
        return None


def _get(path: str, timeout: float = 10.0) -> dict | None:
    try:
        with urllib.request.urlopen(f"{OLLAMA}{path}", timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def installed() -> set[str]:
    data = _get("/api/tags") or {}
    return {m.get("name", "") for m in data.get("models", []) if m.get("name")}


def loaded() -> set[str]:
    data = _get("/api/ps") or {}
    return {m.get("name", "") for m in data.get("models", []) if m.get("name")}


def main() -> int:
    for attempt in range(1, RETRIES + 1):
        if _get("/api/tags") is not None:
            break
        print(f"Ollama aún no responde ({attempt}/{RETRIES}); espero 10s", flush=True)
        time.sleep(10)
    else:
        print("Ollama no respondió; nada que precalentar", flush=True)
        return 1

    have = installed()
    warm = loaded()
    for model in MODELS:
        if model not in have:
            print(f"{model}: no está descargado, lo salto", flush=True)
            continue
        if model in warm:
            print(f"{model}: ya cargado", flush=True)
            continue
        print(f"{model}: precalentando...", flush=True)
        t0 = time.time()
        res = _post("/api/generate", {"model": model, "prompt": "ok", "stream": False,
                                      "keep_alive": KEEP_ALIVE,
                                      "options": {"num_predict": 1}})
        print(f"{model}: {'listo' if res else 'falló'} en {time.time()-t0:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
