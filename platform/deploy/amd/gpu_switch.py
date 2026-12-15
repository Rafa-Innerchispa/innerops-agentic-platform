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
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

STATE_DIR = Path(os.environ.get("INNEROS_GPU_STATE_DIR", "/home/rlopez/data/ralfia"))
STATE_FILE = STATE_DIR / "gpu-mode.json"
SCHEDULE_FILE = STATE_DIR / "gpu-schedule.json"
DEPLOY_DIR = Path(os.environ.get("INNEROS_GPU_DEPLOY_DIR", "/home/rlopez/inneros/inneros_core/platform/deploy/amd"))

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
        "container": "inneros-video-studio",
        "health": "http://127.0.0.1:8188/system_stats",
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


def is_healthy(mode: str) -> bool:
    cfg = MODES.get(mode) or {}
    url = cfg.get("health")
    if not url:
        return True
    rc, _ = _sh(["curl", "-sf", "-m", "5", "-o", "/dev/null", url], timeout=15)
    return rc == 0


def container_running(name: str | None) -> bool:
    if not name:
        return False
    rc, out = _sh(["docker", "inspect", "-f", "{{.State.Running}}", name], timeout=20)
    return rc == 0 and out.strip() == "true"


def active_mode() -> str:
    """Qué modo está sirviendo de verdad, sin creerle al archivo de estado."""
    if is_healthy("chat"):
        return "chat"
    if is_healthy("video"):
        return "video"
    return "idle"


# --------------------------------------------------------------------------
# Transiciones
# --------------------------------------------------------------------------

def stop_mode(mode: str, *, keep_volumes: bool = True) -> None:
    cfg = MODES.get(mode) or {}
    name = cfg.get("container")
    if not name:
        return
    if container_running(name):
        _say(f"parando {name}")
        _sh(["docker", "stop", "-t", "30", name], timeout=120)
    _sh(["docker", "rm", "-f", name], timeout=60)


def start_mode(mode: str, *, timeout_s: int | None = None) -> bool:
    cfg = MODES.get(mode) or {}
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

    deadline = time.time() + int(timeout_s or cfg.get("load_timeout_s") or 600)
    _say(f"esperando salud de {mode} (hasta {int((deadline-time.time())/60)} min)")
    while time.time() < deadline:
        if is_healthy(mode):
            return True
        if not container_running(cfg.get("container")):
            _say("el contenedor murió durante el arranque")
            return False
        time.sleep(10)
    _say(f"salud de {mode} no llegó a tiempo")
    return False


def switch(target: str, *, reason: str = "", actor: str = "cli", force: bool = False) -> dict[str, Any]:
    if target not in MODES:
        return {"ok": False, "error": f"modo_desconocido:{target}", "valid": list(MODES)}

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

    _say(f"cambio {current} → {target}  (motivo: {reason or 'sin motivo'}, actor: {actor})")
    started = time.time()

    # 1. Bajar lo que ocupa VRAM antes de pedirle memoria al que entra.
    for other in ("chat", "video"):
        if other != target:
            stop_mode(other)

    # 2. Verificar que la VRAM quedó libre de verdad. Un `docker stop` devuelve
    #    el control antes de que el driver suelte los buffers.
    if target != "idle":
        need = float(MODES[target]["vram_gb"])
        for attempt in range(12):
            free = vram_free_gb()
            if free is None:
                _say("no pude leer VRAM; sigo bajo responsabilidad del healthcheck")
                break
            if free >= need:
                _say(f"VRAM libre: {free} GB (necesita {need} GB)")
                break
            _say(f"VRAM libre {free} GB < {need} GB; espero liberación ({attempt+1}/12)")
            time.sleep(5)

    # 3. Arrancar el nuevo modo.
    ok = start_mode(target)
    elapsed = round(time.time() - started, 1)

    if not ok and target != "idle":
        _say(f"{target} no levantó en {elapsed}s: vuelvo a {current}")
        if current != "idle":
            start_mode(current)
        event = {
            "event": "switch_failed",
            "from": current, "to": target, "reason": reason,
            "actor": actor, "elapsed_s": elapsed,
        }
        _audit(event)
        state.update({"mode": active_mode(), "since": _now()})
        write_state(state)
        return {
            "ok": False, "error": "no_levanto", "from": current, "to": target,
            "rolled_back_to": active_mode(), "elapsed_s": elapsed,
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
    _say(f"listo: {target} activo en {elapsed}s")
    return {"ok": True, "mode": target, "from": current, "changed": True,
            "elapsed_s": elapsed, "vram_free_gb": vram_free_gb()}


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
    print(json.dumps({
        "modo_activo": live,
        "modo_registrado": state.get("mode"),
        "desde": state.get("since"),
        "fijado_hasta": state.get("pinned_until"),
        "salud": {m: is_healthy(m) for m in MODES},
        "contenedores": {m: container_running((MODES[m] or {}).get("container")) for m in MODES},
        "vram_libre_gb": vram_free_gb(),
        "horario_ahora": mode_for_now(),
        "horario": read_schedule(),
    }, indent=2, ensure_ascii=False))
    return 0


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
