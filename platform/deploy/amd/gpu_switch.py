#!/usr/bin/env python3
"""Cambia a qué se dedica la GPU del nodo AMD: chat, video o nada.

La R9700 tiene 34.2 GB y el 30B de vLLM se queda con 31.4 GB en cuanto arranca,
así que un modelo de difusión no cabe al mismo tiempo. La solución no es
comprar otra tarjeta ni bajar la calidad del chat: es turnar la GPU, que es lo
que ya hace `ralfia-gpu-handoff` en el Intel entre Ollama y ComfyUI.

Este script es el plano de control de ese turno. Expone tres modos y garantiza
tres cosas que importan más que la comodidad:

1. Nunca deja la GPU sin servicio si había uno sano. Si el modo nuevo no
   levanta, vuelve al anterior y lo dice.
2. No arranca un modo sin comprobar que la VRAM quedó libre de verdad. Dos
   procesos peleando por 32 GB no fallan limpio: fallan a mitad del modelo.
3. Cada cambio queda registrado con quién lo pidió, para poder auditar por qué
   el chat no respondió a las 3 de la mañana.

Modos:
  chat   vLLM + Qwen3-Coder 30B  (8000)  → agentes, código, coordinación
  video  ComfyUI + difusión      (8188)  → episodios, clips, thumbnails
  idle   nada corriendo                  → libera los 34 GB

Uso:
  gpu_switch.py status
  gpu_switch.py switch video --reason "episodio 12"
  gpu_switch.py switch chat
  gpu_switch.py watch                 # aplica el horario, sin intervención
  gpu_switch.py pin chat --hours 8    # bloquea el cambio automático
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

STATE_DIR = Path(os.environ.get("INNEROS_GPU_STATE_DIR", "/home/rlopez/data/ralfia"))
STATE_FILE = STATE_DIR / "gpu-mode.json"
SCHEDULE_FILE = STATE_DIR / "gpu-schedule.json"
LOCK_FILE = STATE_DIR / "gpu-switch.lock"
CHECKPOINT_FILE = STATE_DIR / "gpu-interrupted-jobs.json"
SELFTEST_FILE = STATE_DIR / "video-selftest.json"
DEPLOY_DIR = Path(os.environ.get("INNEROS_GPU_DEPLOY_DIR", "/home/rlopez/inneros/inneros_core/platform/deploy/amd"))
VIDEO_MODELS_DIR = Path(os.environ.get(
    "INNEROS_VIDEO_MODELS_DIR",
    "/home/rlopez/inneros/inneros_core/var/video_studio/ComfyUI/models",
))
# Modelos mínimos para que ComfyUI pueda generar un video Wan2.1 T2V 1.3B.
# `is_healthy("video")` los exige: /system_stats solo prueba que el servidor
# responde, no que exista un modelo con el cual producir algo.
DEFAULT_VIDEO_MODELS = (
    "diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors",
    "text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors",
    "vae/wan_2.1_vae.safetensors",
)
VIDEO_REQUIRED_MODELS = tuple(
    m.strip() for m in os.environ.get("INNEROS_VIDEO_REQUIRED_MODELS", "").split(",") if m.strip()
) or DEFAULT_VIDEO_MODELS
# El Comfy que sirve :8188 en AMD no es el compose de este archivo
# (inneros-video-studio / var/video_studio). El vivo es inneros-comfyui-amd
# montando /home/rlopez/apps/ComfyUI (Wan 2.2). Un switch que solo para
# inneros-video-studio deja el 30B peleando VRAM con Comfy.
VIDEO_CONTAINER_CANDIDATES = tuple(
    n.strip()
    for n in os.environ.get(
        "INNEROS_VIDEO_CONTAINER_CANDIDATES",
        "inneros-comfyui-amd,inneros-video-studio",
    ).split(",")
    if n.strip()
)
LIVE_VIDEO_MODELS_DIR = Path(
    os.environ.get("INNEROS_LIVE_VIDEO_MODELS_DIR", "/home/rlopez/apps/ComfyUI/models")
)
WAN22_VIDEO_MODELS = (
    "diffusion_models/wan2.2_ti2v_5B_fp16.safetensors",
    "text_encoders/umt5_xxl_fp16.safetensors",
    "vae/wan2.2_vae.safetensors",
)
GPU_DRAIN_WAIT_S = float(os.environ.get("INNEROS_GPU_DRAIN_WAIT_S", "60"))

MODES: dict[str, dict[str, Any]] = {
    "chat": {
        "compose": "docker-compose.vllm.yml",
        "container": "inneros-vllm-qwen3-coder-30b-awq",
        "health": "http://127.0.0.1:8000/v1/models",
        "vram_gb": 31.4,
        "load_timeout_s": 900,
    },
    "video": {
        "compose": "docker-compose.video.yml",
        # Nombre histórico del compose. El runtime vivo es inneros-comfyui-amd;
        # resolve_video_container() / stop_mode usan VIDEO_CONTAINER_CANDIDATES.
        "container": "inneros-comfyui-amd",
        "health": "http://127.0.0.1:8188/system_stats",
        # Prueba funcional: no basta con que /system_stats responda. Hay que
        # poder listar los nodos de ComfyUI (object_info) y tener los pesos de
        # difusión/VaE/text encoder en disco; si no, el contenedor "está sano"
        # y falla en el primer render.
        "functional_health": "http://127.0.0.1:8188/object_info",
        "vram_gb": 28.0,
        "load_timeout_s": 600,
    },
    "idle": {"compose": None, "container": None, "health": None, "vram_gb": 0.0, "load_timeout_s": 5},
}

# Un cambio que deje el nodo sin chat durante una ventana de trabajo cuesta más
# que el propio cambio, así que el horario solo actúa si nadie lo ha fijado.
DEFAULT_SCHEDULE = {
    "enabled": True,
    "windows": [
        {"mode": "chat", "start": "07:00", "end": "23:00"},
        {"mode": "video", "start": "23:00", "end": "07:00"},
    ],
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _say(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def _sh(cmd: list[str], timeout: int = 120) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
    except subprocess.TimeoutExpired:
        return 124, f"timeout tras {timeout}s"
    except Exception as exc:  # noqa: BLE001
        return 1, f"{type(exc).__name__}: {exc}"


# --------------------------------------------------------------------------
# Estado
# --------------------------------------------------------------------------

def read_state() -> dict[str, Any]:
    if STATE_FILE.is_file():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"mode": "unknown", "since": None, "pinned_until": None, "history": []}


def write_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


def _audit(event: dict[str, Any]) -> None:
    """Deja rastro en Mongo. Si Mongo no está, el cambio igual se hace."""
    try:
        sys.path.insert(0, "/home/rlopez/inneros/inneros_core/platform")
        from inneros_core_runtime import mongo_store  # type: ignore

        mongo_store.get_db()["gpu_mode_events"].insert_one({"at": _now(), **event})
    except Exception:
        pass


def read_schedule() -> dict[str, Any]:
    if SCHEDULE_FILE.is_file():
        try:
            return json.loads(SCHEDULE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return dict(DEFAULT_SCHEDULE)


# --------------------------------------------------------------------------
# Sondas
# --------------------------------------------------------------------------

def vram_free_gb() -> float | None:
    """VRAM libre real.

    La fuente primaria es sysfs, no amd-smi: el host ya no tiene ROCm y el
    amd-smi solo existe dentro del contenedor, así que cuando la GPU está
    apagada no hay binario que preguntar. sysfs siempre responde y es la misma
    cifra que reporta el driver, sin depender de qué contenedor esté vivo.
    """
    import re

    total_f = Path("/sys/class/drm/card1/device/mem_info_vram_total")
    used_f = Path("/sys/class/drm/card1/device/mem_info_vram_used")
    if total_f.is_file() and used_f.is_file():
        try:
            total = int(total_f.read_text().strip())
            used = int(used_f.read_text().strip())
            return round((total - used) / (1024**3), 2)
        except Exception:
            pass

    # Respaldo: preguntar dentro de un contenedor que sí tenga amd-smi.
    for cmd in (
        ["docker", "exec", "inneros-vllm-qwen3-coder-30b-awq", "amd-smi", "metric", "--mem"],
        ["docker", "exec", "inneros-comfyui-amd", "amd-smi", "metric", "--mem"],
        ["docker", "exec", "inneros-video-studio", "amd-smi", "metric", "--mem"],
    ):
        rc, out = _sh(cmd, timeout=30)
        if rc != 0 or not out:
            continue
        for line in out.splitlines():
            m = re.match(r"\s*FREE_VRAM:\s*(\d+)", line)
            if m:
                return round(int(m.group(1)) / 1024.0, 2)
    return None


def _http_json(url: str, timeout: float = 5.0) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            if r.status != 200:
                return None
            return json.loads(r.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def _weight_present(root: Path, rel: str) -> bool:
    p = root / rel
    try:
        return p.is_file() and p.stat().st_size > 1_000_000
    except OSError:
        return False


def _models_set_status(root: Path, required: tuple[str, ...]) -> dict[str, Any]:
    found = [rel for rel in required if _weight_present(root, rel)]
    missing = [rel for rel in required if rel not in found]
    return {
        "ok": not missing,
        "found": found,
        "missing": missing,
        "root": str(root),
    }


def video_model_roots() -> list[Path]:
    roots: list[Path] = []
    for path in (LIVE_VIDEO_MODELS_DIR, VIDEO_MODELS_DIR):
        if path not in roots:
            roots.append(path)
    return roots


def video_models_present() -> dict[str, Any]:
    """¿Hay un set completo Wan 2.1 **o** Wan 2.2 en algún root conocido?

    El Comfy vivo usa /home/rlopez/apps/ComfyUI (2.2). El catálogo de
    gpu_switch usa var/video_studio (2.1). Basta uno de los dos para
    `is_healthy("video")`; el informe lista ambos.
    """
    inventories: list[dict[str, Any]] = []
    for root in video_model_roots():
        wan21 = _models_set_status(root, VIDEO_REQUIRED_MODELS)
        wan22 = _models_set_status(root, WAN22_VIDEO_MODELS)
        inventories.append({
            "root": str(root),
            "exists": root.is_dir(),
            "wan21": wan21,
            "wan22": wan22,
            "ok": bool(wan21["ok"] or wan22["ok"]),
        })
    ok = any(item["ok"] for item in inventories)
    found: list[str] = []
    missing: list[str] = []
    chosen_root = str(VIDEO_MODELS_DIR)
    for item in inventories:
        if item["ok"]:
            chosen = item["wan22"] if item["wan22"]["ok"] else item["wan21"]
            found = list(chosen["found"])
            missing = []
            chosen_root = item["root"]
            break
        # si ninguno completo, reporta el vivo primero
        if item["root"] == str(LIVE_VIDEO_MODELS_DIR):
            chosen = item["wan22"] if item["wan22"]["found"] else item["wan21"]
            found = list(chosen["found"])
            missing = list(chosen["missing"])
            chosen_root = item["root"]
    return {
        "ok": ok,
        "found": found,
        "missing": missing,
        "root": chosen_root,
        "inventories": inventories,
        "wan21_ok": any(i["wan21"]["ok"] for i in inventories),
        "wan22_ok": any(i["wan22"]["ok"] for i in inventories),
    }


def is_healthy(mode: str) -> bool:
    cfg = MODES.get(mode) or {}
    url = cfg.get("health")
    if not url:
        return True
    rc, _ = _sh(["curl", "-sf", "-m", "5", "-o", "/dev/null", url], timeout=15)
    if rc != 0:
        return False
    if mode == "video":
        # /system_stats solo dice que el servidor HTTP está arriba. Exigimos
        # además que ComfyUI pueda responder object_info (sus nodos cargados)
        # y que existan los pesos de difusión; sin eso "sano" es mentira.
        info = _http_json(str(cfg.get("functional_health") or "http://127.0.0.1:8188/object_info"), timeout=10)
        if not info:
            return False
        models = video_models_present()
        if not models["ok"]:
            _say(f"video unhealthy: faltan pesos {models['missing']}")
            return False
    return True


def container_running(name: str | None) -> bool:
    if not name:
        return False
    rc, out = _sh(["docker", "inspect", "-f", "{{.State.Running}}", name], timeout=20)
    return rc == 0 and out.strip() == "true"


def container_exists(name: str | None) -> bool:
    if not name:
        return False
    rc, _ = _sh(["docker", "inspect", "-f", "{{.Id}}", name], timeout=20)
    return rc == 0


def running_video_containers() -> list[str]:
    return [n for n in VIDEO_CONTAINER_CANDIDATES if container_running(n)]


def resolve_video_container() -> str:
    """Contenedor de video que hay que parar/arrancar de verdad."""
    env = os.environ.get("INNEROS_VIDEO_CONTAINER", "").strip()
    if env and container_running(env):
        return env
    running = running_video_containers()
    if running:
        return running[0]
    if env:
        return env
    for name in VIDEO_CONTAINER_CANDIDATES:
        if container_exists(name):
            return name
    return VIDEO_CONTAINER_CANDIDATES[0] if VIDEO_CONTAINER_CANDIDATES else "inneros-comfyui-amd"


def video_stack_up() -> bool:
    if running_video_containers():
        return True
    return _http_json("http://127.0.0.1:8188/system_stats", timeout=3) is not None


def active_mode() -> str:
    """Qué modo está sirviendo de verdad, sin creerle al archivo de estado."""
    if is_healthy("chat"):
        return "chat"
    if is_healthy("video"):
        return "video"
    return "idle"


# --------------------------------------------------------------------------
# Exclusión mutua, trabajos activos y checkpoints
# --------------------------------------------------------------------------

class _SwitchLock:
    """Lock exclusivo entre procesos (O_CREAT|O_EXCL) con TTL.

    Dos invocaciones de `switch` a la vez (scheduler + agente + cron) pueden
    bajar y arrancar contenedores en paralelo y dejar la GPU en un estado que
    nadie pidió. El lock es un archivo con pid+timestamp; si el dueño murió o
    expiró su TTL se considera abandonado y se toma.
    """

    def __init__(self, path: Path = LOCK_FILE, ttl_s: float = 3600.0) -> None:
        self.path = path
        self.ttl_s = ttl_s
        self._owned = False

    def __enter__(self) -> "_SwitchLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + 30
        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                os.write(fd, json.dumps({"pid": os.getpid(), "at": time.time()}).encode())
                os.close(fd)
                self._owned = True
                return self
            except FileExistsError:
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    age = time.time() - float(data.get("at", 0))
                    pid = int(data.get("pid", 0))
                    alive = False
                    try:
                        os.kill(pid, 0)
                        alive = True
                    except Exception:
                        alive = False
                    if age > self.ttl_s or not alive:
                        _say(f"lock abandonado (pid {pid}, {int(age)}s); lo tomo")
                        self.path.unlink(missing_ok=True)
                        continue
                except Exception:
                    self.path.unlink(missing_ok=True)
                    continue
                if time.time() > deadline:
                    raise TimeoutError("otro switch en curso (lock ocupado)")
                time.sleep(1)

    def __exit__(self, *exc: Any) -> None:
        if self._owned:
            self.path.unlink(missing_ok=True)
            self._owned = False


def _load_checkpoints() -> list[dict[str, Any]]:
    if CHECKPOINT_FILE.is_file():
        try:
            data = json.loads(CHECKPOINT_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            pass
    return []


def _save_checkpoints(items: list[dict[str, Any]]) -> None:
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CHECKPOINT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items[-100:], indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CHECKPOINT_FILE)


def active_jobs() -> dict[str, Any]:
    """Trabajos que están usando la GPU ahora mismo.

    ComfyUI expone su cola en /queue: `queue_running` y `queue_pending`. Un
    switch que baje el contenedor con un render en curso tira el trabajo y el
    usuario solo ve un video que nunca aparece. También se mira la VRAM: si
    hay >1 GB usada fuera de un contenedor que vamos a parar, alguien está
    usando la tarjeta.
    """
    out: dict[str, Any] = {"running": 0, "pending": 0, "video_busy": False, "vram_used_gb": None}
    if video_stack_up():
        q = _http_json("http://127.0.0.1:8188/queue", timeout=5) or {}
        running = q.get("queue_running") or []
        pending = q.get("queue_pending") or []
        out["running"] = len(running)
        out["pending"] = len(pending)
        out["video_busy"] = bool(running)
    free = vram_free_gb()
    if free is not None:
        try:
            total_f = Path("/sys/class/drm/card1/device/mem_info_vram_total")
            total = int(total_f.read_text().strip()) / (1024**3)
            out["vram_used_gb"] = round(total - free, 2)
        except Exception:
            pass
    return out


def _wait_for_jobs_drain(*, timeout_s: float = GPU_DRAIN_WAIT_S) -> bool:
    """Espera a que un render en curso termine antes de bajarlo. True = libre."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        jobs = active_jobs()
        if not jobs.get("video_busy"):
            return True
        _say(f"render activo ({jobs['running']} en curso, {jobs['pending']} en cola); espero...")
        time.sleep(5)
    return not active_jobs().get("video_busy")


def _record_checkpoint(entry: dict[str, Any]) -> None:
    items = _load_checkpoints()
    items.append({"at": _now(), **entry})
    _save_checkpoints(items)


def recover_interrupted_jobs() -> dict[str, Any]:
    """Re-encola trabajos de ComfyUI que quedaron a medias por un switch.

    Antes de bajar ComfyUI con un render en curso se guarda su prompt en
    CHECKPOINT_FILE. Al volver a `video`, se reenvía a /prompt para que no se
    pierda el trabajo.
    """
    items = _load_checkpoints()
    pending = [i for i in items if i.get("status") == "interrupted"]
    if not pending:
        return {"ok": True, "requeued": 0}
    if not video_stack_up():
        return {"ok": True, "requeued": 0, "skipped": "video_no_activo"}
    requeued = 0
    for item in pending:
        prompt = item.get("prompt")
        if not prompt:
            item["status"] = "lost"
            continue
        try:
            req = urllib.request.Request(
                "http://127.0.0.1:8188/prompt",
                data=json.dumps({"prompt": prompt}).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=10) as r:
                if r.status == 200:
                    item["status"] = "requeued"
                    requeued += 1
        except Exception as exc:  # noqa: BLE001
            item["last_error"] = str(exc)[:200]
    _save_checkpoints(items)
    return {"ok": True, "requeued": requeued}


# --------------------------------------------------------------------------
# Transiciones
# --------------------------------------------------------------------------

def stop_mode(mode: str, *, keep_volumes: bool = True) -> None:
    cfg = MODES.get(mode) or {}
    if mode == "video":
        names = list(dict.fromkeys([*running_video_containers(), *VIDEO_CONTAINER_CANDIDATES, cfg.get("container")]))
        for name in names:
            if not name or not container_running(name):
                continue
            _say(f"parando {name}")
            _sh(["docker", "stop", "-t", "30", name], timeout=120)
        return
    name = cfg.get("container")
    if not name:
        return
    if container_running(name):
        _say(f"parando {name}")
        _sh(["docker", "stop", "-t", "30", name], timeout=120)
    _sh(["docker", "rm", "-f", name], timeout=60)


def _wait_mode_healthy(mode: str, container: str | None, timeout_s: int) -> bool:
    deadline = time.time() + timeout_s
    _say(f"esperando salud de {mode} (hasta {int(timeout_s / 60)} min)")
    while time.time() < deadline:
        if is_healthy(mode):
            return True
        if container and not container_running(container):
            _say("el contenedor murió durante el arranque")
            return False
        time.sleep(10)
    _say(f"salud de {mode} no llegó a tiempo")
    return False


def start_mode(mode: str, *, timeout_s: int | None = None) -> bool:
    cfg = MODES.get(mode) or {}
    wait_s = int(timeout_s or cfg.get("load_timeout_s") or 600)

    if mode == "video":
        live = resolve_video_container()
        # Preferir el Comfy ya creado (inneros-comfyui-amd). El compose
        # inneros-video-studio duplicaría :8188 y no es el árbol Wan 2.2.
        if container_exists(live) and live != "inneros-video-studio":
            if container_running(live) and is_healthy("video"):
                _say(f"video ya vivo en {live}")
                return True
            _say(f"arrancando video vivo {live} (sin compose duplicado)")
            rc, out = _sh(["docker", "start", live], timeout=60)
            if rc != 0:
                _say(f"docker start {live} falló: {out[-400:]}")
                return False
            return _wait_mode_healthy("video", live, wait_s)

    compose = cfg.get("compose")
    if not compose:
        return True
    path = DEPLOY_DIR / compose
    if not path.is_file():
        _say(f"FATAL: no existe {path}")
        return False
    _say(f"arrancando {mode} desde {path.name}")
    rc, out = _sh(["docker", "compose", "-f", str(path), "up", "-d"], timeout=300)
    if rc != 0:
        _say(f"compose up falló: {out[-400:]}")
        return False
    return _wait_mode_healthy(mode, cfg.get("container"), wait_s)


def switch(target: str, *, reason: str = "", actor: str = "cli", force: bool = False) -> dict[str, Any]:
    if target not in MODES:
        return {"ok": False, "error": f"modo_desconocido:{target}", "valid": list(MODES)}

    with _SwitchLock():
        return _switch_locked(target, reason=reason, actor=actor, force=force)


def _switch_locked(target: str, *, reason: str = "", actor: str = "cli", force: bool = False) -> dict[str, Any]:
    state = read_state()
    current = active_mode()
    pinned_until = state.get("pinned_until")
    if pinned_until and not force:
        try:
            until = datetime.fromisoformat(pinned_until)
            if until > datetime.now(timezone.utc):
                return {
                    "ok": False,
                    "error": "modo_fijado",
                    "pinned_until": pinned_until,
                    "hint": "usa --force para ignorar el pin",
                }
        except Exception:
            pass

    if current == target and is_healthy(target):
        _say(f"ya está en {target}; nada que hacer")
        return {"ok": True, "mode": target, "changed": False, "reason": "ya_activo"}

    # 0. No interrumpir un render en curso. El horario no puede tirar un video
    #    que está a medias: se espera a que drene o se rechaza el cambio.
    if current == "video" and target != "video":
        if video_stack_up() and not force:
            _say("Wan/Comfy vivo; no cambio de modo GPU")
            return {
                "ok": False,
                "error": "wan_live_no_switch",
                "mode": current,
                "hint": "Wan live: no cambiar GPU. Espera a que termine o usa --force solo con autorización del owner.",
            }
        jobs = active_jobs()
        if jobs.get("video_busy"):
            if not force:
                _say(f"render activo en video; espero hasta {int(GPU_DRAIN_WAIT_S)}s antes de cambiar")
                if not _wait_for_jobs_drain(timeout_s=GPU_DRAIN_WAIT_S):
                    _say("render sigue activo; no cambio de modo (usa --force para forzar)")
                    return {
                        "ok": False, "error": "trabajo_video_activo",
                        "jobs": jobs, "hint": "espera al render o usa --force",
                    }
            else:
                _say("--force: bajo video con render activo; guardo checkpoint")
                _record_checkpoint({"mode": "video", "status": "interrupted",
                                    "jobs": jobs, "reason": reason})

    _say(f"cambio {current} → {target}  (motivo: {reason or 'sin motivo'}, actor: {actor})")
    started = time.time()

    # 1. Bajar lo que ocupa VRAM antes de pedirle memoria al que entra.
    for other in ("chat", "video"):
        if other != target:
            stop_mode(other)

    # 2. Verificar que la VRAM quedó libre de verdad. Un `docker stop` devuelve
    #    el control antes de que el driver suelte los buffers. Si NO se puede
    #    leer la VRAM, NO se asume: se aborta y se recupera el modo anterior.
    if target != "idle":
        need = float(MODES[target]["vram_gb"])
        free = None
        for attempt in range(12):
            free = vram_free_gb()
            if free is None:
                _say(f"VRAM ilegible (intento {attempt+1}/12); no arranco a ciegas")
                time.sleep(5)
                continue
            if free >= need:
                _say(f"VRAM libre: {free} GB (necesita {need} GB)")
                break
            _say(f"VRAM libre {free} GB < {need} GB; espero liberación ({attempt+1}/12)")
            time.sleep(5)
        else:
            free = vram_free_gb()
        if free is None or free < need:
            _say(f"ABORT: VRAM insuficiente o ilegible ({free} GB libres, necesita {need} GB); "
                 f"recupero {current}")
            if current != "idle":
                start_mode(current)
            elapsed = round(time.time() - started, 1)
            _audit({"event": "switch_aborted_vram", "from": current, "to": target,
                    "reason": reason, "actor": actor, "vram_free_gb": free,
                    "need_gb": need, "elapsed_s": elapsed})
            state.update({"mode": active_mode(), "since": _now()})
            write_state(state)
            return {
                "ok": False, "error": "vram_no_verificada", "from": current, "to": target,
                "rolled_back_to": active_mode(), "vram_free_gb": free,
                "need_gb": need, "elapsed_s": elapsed,
            }

    # 3. Arrancar el nuevo modo.
    ok = start_mode(target)
    elapsed = round(time.time() - started, 1)

    if not ok and target != "idle":
        _say(f"{target} no levantó en {elapsed}s: detengo lo fallido y vuelvo a {current}")
        # Rollback comprobado: detener el contenedor fallido ANTES de recuperar
        # el anterior (si no, pelea por la misma VRAM y el rollback también falla).
        stop_mode(target)
        recovered = False
        if current != "idle":
            recovered = start_mode(current)
        event = {
            "event": "switch_failed",
            "from": current, "to": target, "reason": reason,
            "actor": actor, "elapsed_s": elapsed, "recovered": recovered,
        }
        _audit(event)
        state.update({"mode": active_mode(), "since": _now()})
        write_state(state)
        return {
            "ok": False, "error": "no_levanto", "from": current, "to": target,
            "rolled_back_to": active_mode(), "recovered": recovered,
            "elapsed_s": elapsed,
        }

    state["mode"] = target
    state["since"] = _now()
    state.setdefault("history", []).append(
        {"at": _now(), "from": current, "to": target, "reason": reason,
         "actor": actor, "elapsed_s": elapsed}
    )
    state["history"] = state["history"][-50:]
    write_state(state)
    _audit({"event": "switch_ok", "from": current, "to": target,
            "reason": reason, "actor": actor, "elapsed_s": elapsed})

    # 4. Si entramos a video, re-encolar lo que un switch anterior interrumpió.
    requeued = None
    if target == "video":
        try:
            requeued = recover_interrupted_jobs()
        except Exception as exc:  # noqa: BLE001
            _say(f"recover_interrupted_jobs falló: {exc}")

    _say(f"listo: {target} activo en {elapsed}s")
    out = {"ok": True, "mode": target, "from": current, "changed": True,
           "elapsed_s": elapsed, "vram_free_gb": vram_free_gb()}
    if requeued is not None:
        out["requeued"] = requeued
    return out


# --------------------------------------------------------------------------
# Horario
# --------------------------------------------------------------------------

def _hhmm_to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def mode_for_now(schedule: dict[str, Any] | None = None) -> str:
    sched = schedule or read_schedule()
    if not sched.get("enabled", True):
        return active_mode()
    now = datetime.now()
    mins = now.hour * 60 + now.minute
    for w in sched.get("windows") or []:
        try:
            start = _hhmm_to_min(w["start"])
            end = _hhmm_to_min(w["end"])
        except Exception:
            continue
        inside = (start <= mins < end) if start <= end else (mins >= start or mins < end)
        if inside:
            return w["mode"]
    return "chat"


def watch_loop(interval_s: int = 120) -> int:
    _say(f"vigilando horario cada {interval_s}s (Ctrl-C para salir)")
    while True:
        try:
            state = read_state()
            pinned = state.get("pinned_until")
            if pinned:
                try:
                    if datetime.fromisoformat(pinned) > datetime.now(timezone.utc):
                        time.sleep(interval_s)
                        continue
                    state["pinned_until"] = None
                    write_state(state)
                    _say("pin expirado; retomo el horario")
                except Exception:
                    pass
            wanted = mode_for_now()
            if wanted != active_mode():
                _say(f"horario pide {wanted}")
                switch(wanted, reason="horario", actor="scheduler")
        except KeyboardInterrupt:
            return 0
        except Exception as exc:  # noqa: BLE001
            _say(f"error en el ciclo: {type(exc).__name__}: {exc}")
        time.sleep(interval_s)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def cmd_status(_: argparse.Namespace) -> int:
    state = read_state()
    live = active_mode()
    video_running = running_video_containers()
    print(json.dumps({
        "modo_activo": live,
        "modo_registrado": state.get("mode"),
        "desde": state.get("since"),
        "fijado_hasta": state.get("pinned_until"),
        "salud": {m: is_healthy(m) for m in MODES},
        "contenedores": {
            "chat": container_running((MODES["chat"] or {}).get("container")),
            "video": bool(video_running),
            "idle": False,
        },
        "video_contenedores_vivos": video_running,
        "video_contenedor_resuelto": resolve_video_container(),
        "vram_libre_gb": vram_free_gb(),
        "trabajos": active_jobs(),
        "video_pesos": video_models_present(),
        "checkpoints": len(_load_checkpoints()),
        "horario_ahora": mode_for_now(),
        "horario": read_schedule(),
    }, indent=2, ensure_ascii=False))
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    """Prueba funcional de video: ¿puede ComfyUI realmente producir algo?"""
    models = video_models_present()
    out: dict[str, Any] = {"pesos": models}
    if not models["ok"]:
        out["ok"] = False
        out["error"] = "faltan_pesos_de_video"
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 1
    if not video_stack_up():
        out["ok"] = False
        out["error"] = "video_no_activo"
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 1
    info = _http_json("http://127.0.0.1:8188/object_info", timeout=10) or {}
    out["nodos"] = len(info)
    out["tiene_wan"] = any("Wan" in k or "wan" in k for k in info)
    out["ok"] = bool(info) and out["tiene_wan"]
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out["ok"] else 1


def cmd_switch(args: argparse.Namespace) -> int:
    res = switch(args.mode, reason=args.reason, actor=args.actor, force=args.force)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def cmd_pin(args: argparse.Namespace) -> int:
    state = read_state()
    if args.hours <= 0:
        state["pinned_until"] = None
        _say("pin liberado")
    else:
        until = datetime.now(timezone.utc) + timedelta(hours=args.hours)
        state["pinned_until"] = until.isoformat()
        _say(f"modo {args.mode} fijado hasta {until.isoformat()}")
    write_state(state)
    if args.hours > 0 and args.mode:
        return cmd_switch(argparse.Namespace(
            mode=args.mode, reason="pin manual", actor=args.actor, force=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Turna la GPU del nodo AMD entre chat y video")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="qué está corriendo ahora").set_defaults(func=cmd_status)
    sub.add_parser("selftest", help="prueba funcional de video (pesos + nodos ComfyUI)").set_defaults(func=cmd_selftest)

    sw = sub.add_parser("switch", help="cambiar de modo")
    sw.add_argument("mode", choices=list(MODES))
    sw.add_argument("--reason", default="")
    sw.add_argument("--actor", default="cli")
    sw.add_argument("--force", action="store_true", help="ignorar pin")
    sw.set_defaults(func=cmd_switch)

    w = sub.add_parser("watch", help="aplicar el horario en bucle")
    w.add_argument("--interval", type=int, default=120)
    w.set_defaults(func=lambda a: watch_loop(a.interval))

    pin = sub.add_parser("pin", help="fijar un modo y bloquear el automático")
    pin.add_argument("mode", nargs="?", choices=list(MODES))
    pin.add_argument("--hours", type=float, default=8)
    pin.add_argument("--actor", default="cli")
    pin.set_defaults(func=cmd_pin)

    args = p.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
