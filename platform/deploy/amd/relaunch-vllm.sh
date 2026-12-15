#!/usr/bin/env bash
# Relanzar vLLM con la configuración versionada, revirtiendo si no levanta.
#
# El nodo AMD es el único que sirve el 30B. Un cambio de parámetros que deje
# vLLM sin arrancar deja a todo el sistema con el 7B del Intel, así que aquí no
# se aplica nada sin prueba de salud y vuelta atrás automática.
set -uo pipefail

COMPOSE="${1:-/home/rlopez/inneros/inneros_core/platform/deploy/amd/docker-compose.vllm.yml}"
NAME="inneros-vllm-qwen3-coder-30b-awq"
MODELS="/home/rlopez/inneros/inneros_core/var/local_models"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
LOG="/home/rlopez/data/ralfia/vllm-relaunch-$STAMP.log"

say() { echo "[$(date -u +%H:%M:%S)] $*"; }

say "config: $COMPOSE"
if [[ ! -f "$COMPOSE" ]]; then
  say "FATAL: no existe $COMPOSE"
  exit 1
fi
if [[ ! -d "$MODELS/QuantTrio__Qwen3-Coder-30B-A3B-Instruct-AWQ" ]]; then
  say "FATAL: falta el modelo en $MODELS"
  exit 1
fi

# Guardar cómo estaba, para poder volver exactamente a eso.
say "guardando config actual del contenedor"
docker inspect "$NAME" > "/home/rlopez/data/ralfia/vllm-inspect-$STAMP.json" 2>/dev/null || true

say "relanzando con la nueva config"
docker rm -f "$NAME" >/dev/null 2>&1 || true

# --compatibility no: queremos el compose tal cual. Se usa docker compose v2.
if ! docker compose -f "$COMPOSE" up -d 2>&1 | tee "$LOG"; then
  say "FATAL: compose up falló"
  exit 1
fi

say "esperando salud (hasta 15 min: carga 18 GB de pesos + captura de grafos)"
DEADLINE=$(( $(date +%s) + 900 ))
OK=0
while [[ $(date +%s) -lt $DEADLINE ]]; do
  if curl -sf -m 5 http://127.0.0.1:8000/v1/models >/tmp/vllm-models.json 2>/dev/null; then
    OK=1
    break
  fi
  # Si el contenedor murió, no tiene sentido seguir esperando.
  if [[ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" != "true" ]]; then
    say "el contenedor terminó durante el arranque"
    break
  fi
  sleep 15
done

if [[ $OK -eq 1 ]]; then
  say "SALUD OK"
  cat /tmp/vllm-models.json | head -c 400; echo
  say "concurrencia y KV cache:"
  docker logs "$NAME" 2>&1 | grep -iE "GPU KV cache size|maximum concurrency|Available KV cache" | tail -4
  say "listo. Log: $LOG"
  exit 0
fi

say "SALUD FALLÓ: revirtiendo al contenedor anterior"
docker logs "$NAME" 2>&1 | tail -40

PREV=$(ls -1t /home/rlopez/data/ralfia/vllm-inspect-*.json 2>/dev/null | sed -n 2p)
if [[ -n "${PREV:-}" ]]; then
  say "restaurando desde $PREV"
  # Recrear el contenedor anterior a partir del inspect guardado.
  python3 - "$PREV" <<'PYEOF'
import json, subprocess, sys
cfg = json.load(open(sys.argv[1]))[0]
name = cfg["Name"].lstrip("/")
subprocess.run(["docker", "rm", "-f", name], capture_output=True)
cmd = ["docker", "run", "-d", "--name", name, "--restart", cfg["HostConfig"]["RestartPolicy"]["Name"] or "unless-stopped"]
for b in cfg["HostConfig"].get("Binds") or []:
    cmd += ["-v", b]
for d in cfg["HostConfig"].get("Devices") or []:
    cmd += ["--device", f"{d['PathOnHost']}:{d['PathInContainer']}"]
for k, v in (cfg["Config"].get("Labels") or {}).items():
    if k.startswith("com.docker.compose"):
        continue
    cmd += ["--label", f"{k}={v}"]
for e in cfg["Config"].get("Env") or []:
    cmd += ["-e", e]
cmd += ["--ipc", cfg["HostConfig"].get("IpcMode") or "private"]
cmd += ["--shm-size", str(cfg["HostConfig"].get("ShmSize") or 67108864)]
for so in cfg["HostConfig"].get("SecurityOpt") or []:
    cmd += ["--security-opt", so]
for cp, binds in (cfg["HostConfig"].get("PortBindings") or {}).items():
    for b in binds:
        cmd += ["-p", f"{b.get('HostPort','')}:{cp.split('/')[0]}"]
cmd += [cfg["Config"]["Image"]] + list(cfg["Config"].get("Cmd") or [])
print("ejecutando:", " ".join(cmd[:14]), "...")
r = subprocess.run(cmd, capture_output=True, text=True)
print(r.stdout or r.stderr)
PYEOF
  say "esperando que el anterior vuelva"
  for _ in $(seq 1 40); do
    curl -sf -m 5 http://127.0.0.1:8000/v1/models >/dev/null 2>&1 && { say "ROLLBACK OK: servicio restaurado"; exit 2; }
    sleep 15
  done
  say "ROLLBACK INCOMPLETO: revisar a mano"
  exit 3
fi

say "no hay config previa guardada; el servicio queda caído"
exit 4
