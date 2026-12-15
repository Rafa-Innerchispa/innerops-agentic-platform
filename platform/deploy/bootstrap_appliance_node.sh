#!/usr/bin/env bash
# =============================================================================
# InnerOS Appliance — bootstrap de servidor desde cero (Ubuntu 24.04 LTS)
# =============================================================================
# Convierte un servidor Linux limpio en un nodo InnerOS funcional:
#   - rol `amd`  : GPU de inferencia (vLLM en contenedor ROCm) + estudio de video
#                  (ComfyUI en contenedor ROCm) con turno de GPU y relevo Intel.
#   - rol `intel`: coordinación (Mongo/Qdrant/Temporal/NATS), Ollama de relevo,
#                  MCP + FastAPI de salud y navegador local (Playwright AG-55).
#
# Idempotente: se puede correr varias veces; solo crea lo que falta y no pisa
# configuraciones existentes ni secretos. NO instala ROCm en el host: todo el
# stack de GPU vive en contenedores (menos residuos, upgrades más simples).
#
# Uso:
#   sudo bash bootstrap_appliance_node.sh --role amd   --lan-ip 192.168.1.5
#   sudo bash bootstrap_appliance_node.sh --role intel --lan-ip 192.168.1.4
# Opciones:
#   --role amd|intel        (obligatorio)
#   --lan-ip IP             (obligatorio)
#   --user USER             (por defecto: usuario que invoca sudo)
#   --repo URL              (por defecto: repo oficial de InnerOS)
#   --ref main              (rama/tag a desplegar)
#   --skip-docker           (no instala Docker)
#   --skip-pull             (no descarga imágenes ni pesos)
#   --dry-run               (solo muestra lo que haría)
# =============================================================================
set -euo pipefail

ROLE=""
LAN_IP=""
APP_USER="${SUDO_USER:-${USER:-rlopez}}"
REPO_URL="https://github.com/rafa-innerchispa/innerops-agentic-platform.git"
REF="main"
SKIP_DOCKER=0
SKIP_PULL=0
DRY_RUN=0

CORE_ROOT="/home/${APP_USER}/inneros/inneros_core"
PLATFORM="${CORE_ROOT}/platform"
STATE_DIR="/home/${APP_USER}/data/ralfia"
MODELS_DIR="${CORE_ROOT}/var/local_models"
VIDEO_DIR="${CORE_ROOT}/var/video_studio"
COMMERCE_DIR="/home/${APP_USER}/data/commerce"
COMMERCE_VENV="/home/${APP_USER}/data/venvs/inneros-commerce"

say()  { echo "[$(date -u +%H:%M:%S)] $*"; }
warn() { echo "[$(date -u +%H:%M:%S)] WARN: $*" >&2; }
die()  { echo "[$(date -u +%H:%M:%S)] FATAL: $*" >&2; exit 1; }

usage() {
  sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --role) ROLE="${2:-}"; shift 2 ;;
    --lan-ip) LAN_IP="${2:-}"; shift 2 ;;
    --user) APP_USER="${2:-}"; shift 2 ;;
    --repo) REPO_URL="${2:-}"; shift 2 ;;
    --ref) REF="${2:-}"; shift 2 ;;
    --skip-docker) SKIP_DOCKER=1; shift ;;
    --skip-pull) SKIP_PULL=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage ;;
    *) die "opción desconocida: $1 (usa --help)" ;;
  esac
done

[[ "$ROLE" == "amd" || "$ROLE" == "intel" ]] || die "--role debe ser amd o intel"
[[ -n "$LAN_IP" ]] || die "--lan-ip es obligatorio"
[[ "$(id -u)" == "0" ]] || die "ejecutar con sudo"
id "$APP_USER" >/dev/null 2>&1 || die "usuario $APP_USER no existe"

run() {
  if [[ "$DRY_RUN" == "1" ]]; then
    echo "  [dry-run] $*"
  else
    "$@"
  fi
}

as_user() {
  if [[ "$DRY_RUN" == "1" ]]; then
    echo "  [dry-run as $APP_USER] $*"
  else
    sudo -u "$APP_USER" -H env HOME="/home/${APP_USER}" "$@"
  fi
}

# =============================================================================
# 1. Sistema base
# =============================================================================
say "[1/9] paquetes base y kernel (Ubuntu 24.04)"
if [[ "$DRY_RUN" != "1" ]]; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends \
    ca-certificates curl git jq openssl rsync python3 python3-venv python3-pip \
    sqlite3 htop hwinfo lm-sensors smartmontools netcat-openbsd \
    >/dev/null
  # Kernel HWE: necesario para que amdgpu/gfx1201 (R9700) funcione con ROCm 10.x.
  apt-get install -y -qq --no-install-recommends linux-generic-hwe-24.04 >/dev/null || \
    warn "linux-generic-hwe-24.04 no disponible; continuar con el kernel actual"
fi

if [[ "$ROLE" == "amd" ]]; then
  say "  - GPU AMD: usuario en grupos render/video (sin instalar ROCm en host)"
  run usermod -aG render,video,docker "$APP_USER" || true
  if [[ ! -e /dev/kfd ]]; then
    warn "/dev/kfd no existe: ¿tarjeta AMD presente y amdgpu cargado?"
  fi
  if [[ ! -e /dev/dri ]]; then
    warn "/dev/dri no existe: revisar driver de video"
  fi
fi

# =============================================================================
# 2. Docker Engine + Compose v2
# =============================================================================
if [[ "$SKIP_DOCKER" != "1" ]]; then
  say "[2/9] Docker Engine + Compose v2"
  if ! command -v docker >/dev/null 2>&1; then
    if [[ "$DRY_RUN" != "1" ]]; then
      install -m 0755 -d /etc/apt/keyrings
      curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
      chmod a+r /etc/apt/keyrings/docker.asc
      echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
        > /etc/apt/sources.list.d/docker.list
      apt-get update -qq
      apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
    fi
  fi
  run usermod -aG docker "$APP_USER" || true
  run systemctl enable --now docker
else
  say "[2/9] Docker omitido (--skip-docker)"
fi

# =============================================================================
# 3. Estructura de directorios y usuario
# =============================================================================
say "[3/9] estructura de datos"
for d in \
  "$CORE_ROOT" "$PLATFORM" "$CORE_ROOT/var" "$MODELS_DIR" "$VIDEO_DIR" \
  "$CORE_ROOT/var/deploy-clones" "$STATE_DIR" \
  "/home/${APP_USER}/data/inneros_backups/mongo_coordination" \
  "/home/${APP_USER}/.config/ralfia"; do
  run mkdir -p "$d"
done
if [[ "$DRY_RUN" != "1" ]]; then
  chown -R "$APP_USER:$APP_USER" "/home/${APP_USER}/inneros" "/home/${APP_USER}/data" "/home/${APP_USER}/.config/ralfia"
fi

# =============================================================================
# 4. Código (clon desplegable + runtime pinneado por SHA)
# =============================================================================
say "[4/9] código InnerOS ($REF)"
CLONE="${CORE_ROOT}/var/deploy-clones/innerops-agentic-platform-main"
if [[ ! -d "$CLONE/.git" ]]; then
  run mkdir -p "$(dirname "$CLONE")"
  as_user git clone --depth 1 --branch "$REF" "$REPO_URL" "$CLONE"
else
  as_user git -C "$CLONE" fetch origin "$REF" --depth 1 || warn "fetch falló; usar clon existente"
  as_user git -C "$CLONE" checkout -B main "origin/${REF}" 2>/dev/null || true
fi
if [[ "$DRY_RUN" != "1" && -x "$CLONE/platform/scripts/sync_platform_runtime_from_git.sh" ]]; then
  HEAD_SHA="$(git -C "$CLONE" rev-parse HEAD)"
  INNEROS_PLATFORM_GIT="$CLONE/platform" INNEROS_PLATFORM_RUNTIME="$PLATFORM" \
    bash "$CLONE/platform/scripts/sync_platform_runtime_from_git.sh" --apply --expected-sha "$HEAD_SHA" || \
    warn "sync runtime falló; copiando platform/ directamente"
  if [[ ! -d "$PLATFORM/inneros_core_runtime" ]]; then
    as_user rsync -a --exclude venv/ --exclude .env --exclude .git/ "$CLONE/platform/" "$PLATFORM/"
  fi
  echo "$HEAD_SHA" > "${PLATFORM}/.runtime_git_sha"
  chown "$APP_USER:$APP_USER" "${PLATFORM}/.runtime_git_sha"
fi

# =============================================================================
# 5. Venv Python de la plataforma + dependencias
# =============================================================================
say "[5/9] venv de plataforma"
if [[ ! -x "$PLATFORM/venv/bin/python3" ]]; then
  as_user python3 -m venv "$PLATFORM/venv"
fi
if [[ "$DRY_RUN" != "1" ]]; then
  as_user "$PLATFORM/venv/bin/pip" install --no-input --quiet --upgrade pip >/dev/null
  as_user "$PLATFORM/venv/bin/pip" install --no-input --quiet -r "$PLATFORM/requirements.txt" >/dev/null || \
    warn "algunas dependencias de requirements.txt fallaron; revisar"
  if [[ "$ROLE" == "intel" ]]; then
    # Playwright + Chromium para AG-55 (navegador local sin créditos externos).
    as_user "$PLATFORM/venv/bin/pip" install --no-input --quiet playwright >/dev/null || \
      warn "playwright no se instaló"
    as_user "$PLATFORM/venv/bin/python3" -m playwright install chromium >/dev/null || \
      warn "Chromium de Playwright no se descargó"
  fi
fi

# =============================================================================
# 6. Configuración (.env) desde plantilla — sin secretos en git
# =============================================================================
say "[6/9] .env desde plantilla (0600)"
TEMPLATE="${PLATFORM}/deploy/env/appliance.template.env"
[[ -f "$TEMPLATE" ]] || die "falta $TEMPLATE (¿sync incompleto?)"
ENV_FILE="${PLATFORM}/.env"
if [[ ! -f "$ENV_FILE" ]]; then
  run cp "$TEMPLATE" "$ENV_FILE"
  if [[ "$DRY_RUN" != "1" ]]; then
    sed -i "s/^NODE_ROLE=.*/NODE_ROLE=${ROLE}/" "$ENV_FILE"
    sed -i "s/^RALFIA_NODE=.*/RALFIA_NODE=${ROLE}/" "$ENV_FILE"
    sed -i "s/^RALFIA_LAN_IP=.*/RALFIA_LAN_IP=${LAN_IP}/" "$ENV_FILE"
    if [[ "$ROLE" == "intel" ]]; then
      sed -i "s/^RALFIA_NODE=.*/RALFIA_NODE=primary/" "$ENV_FILE"
      sed -i "s/^MCP_LAN_URL=.*/MCP_LAN_URL=http:\/\/${LAN_IP}:8102\/mcp/" "$ENV_FILE"
      sed -i "s/^RAPHI_IA_PUBLIC_URL=.*/RAPHI_IA_PUBLIC_URL=http:\/\/${LAN_IP}:8101/" "$ENV_FILE"
    else
      sed -i "s/^MONGO_URI=.*/MONGO_URI=mongodb:\/\/192.168.1.4:27017\//" "$ENV_FILE"
    fi
    chmod 0600 "$ENV_FILE"
    chown "$APP_USER:$APP_USER" "$ENV_FILE"
  fi
  say "  creado $ENV_FILE — el cliente debe rellenar sus API keys (ver README del appliance)"
else
  say "  $ENV_FILE ya existe; no se toca"
fi

# Clave maestra del Owner Vault: generarla solo si no existe (nunca rotarla).
VAULT_KEY="/home/${APP_USER}/.config/ralfia/vault.key"
if [[ ! -f "$VAULT_KEY" && "$DRY_RUN" != "1" ]]; then
  python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())' \
    > "$VAULT_KEY" 2>/dev/null || \
    python3 -c 'import os,base64; print(base64.urlsafe_b64encode(os.urandom(32)).decode())' > "$VAULT_KEY"
  chmod 0600 "$VAULT_KEY"
  chown "$APP_USER:$APP_USER" "$VAULT_KEY"
  say "  creada clave maestra del vault en $VAULT_KEY (respaldar offline)"
fi

# =============================================================================
# 7. Servicios por rol
# =============================================================================
if [[ "$ROLE" == "intel" ]]; then
  say "[7/9] rol intel: Mongo/Qdrant/Temporal/NATS + Ollama relevo"
  # Stack de datos (contenedores). Usar compose del repo si existe; si no, mínimo.
  COMPOSE_DATA="${PLATFORM}/deploy/coord/docker-compose.data.yml"
  if [[ -f "$COMPOSE_DATA" ]]; then
    run docker compose -f "$COMPOSE_DATA" up -d
  else
    warn "no existe $COMPOSE_DATA; iniciar Mongo/Qdrant/Temporal/NATS manualmente o desde compose versionado"
    # Fallback mínimo: Mongo en contenedor con volumen persistente.
    if ! docker ps --format '{{.Names}}' | grep -qx mongodb; then
      run docker run -d --name mongodb --restart unless-stopped \
        -p 127.0.0.1:27017:27017 \
        -v inneros_mongo_data:/data/db mongo:7
    fi
  fi

  # Ollama de relevo (GPU NVIDIA/CPU en el Intel).
  if ! command -v ollama >/dev/null 2>&1; then
    if [[ "$DRY_RUN" != "1" ]]; then
      curl -fsSL https://ollama.com/install.sh | sh
    fi
  fi
  run systemctl enable --now ollama || true
  if [[ "$SKIP_PULL" != "1" ]]; then
    say "  descargando modelo de relevo (qwen2.5-coder:7b)"
    as_user ollama pull qwen2.5-coder:7b || warn "no se pudo bajar el 7B; reintentar luego"
  fi

  # Unidades systemd de usuario: MCP, FastAPI (browser broker), relevo y warm.
  UNIT_DIR="/home/${APP_USER}/.config/systemd/user"
  run mkdir -p "$UNIT_DIR"
  for unit in ralfia-mcp.service ralfia-app.service inneros-inference-relief.service inneros-warm-models.service; do
    SRC="${PLATFORM}/systemd/${unit}"
    if [[ -f "$SRC" ]]; then
      run cp "$SRC" "$UNIT_DIR/"
      if [[ "$DRY_RUN" != "1" ]]; then
        sed -i "s#/home/rlopez#/home/${APP_USER}#g" "$UNIT_DIR/${unit}"
        chown "$APP_USER:$APP_USER" "$UNIT_DIR/${unit}"
      fi
    else
      warn "falta unidad $SRC"
    fi
  done
  as_user systemctl --user daemon-reload || true
  for unit in ralfia-mcp.service ralfia-app.service inneros-warm-models.service inneros-inference-relief.service; do
    if [[ -f "$UNIT_DIR/${unit}" ]]; then
      as_user systemctl --user enable --now "${unit}" || warn "no arrancó ${unit}"
    fi
  done
  # Linger para que las unidades de usuario arranquen sin sesión SSH.
  run loginctl enable-linger "$APP_USER" || true

else
  say "[7/9] rol amd: vLLM (ROCm contenedor) + ComfyUI + GPU switcher"
  # Imágenes ROCm (se descargan una vez; ~40-110 GB).
  if [[ "$SKIP_PULL" != "1" ]]; then
    say "  descargando imágenes ROCm (esto puede tardar)"
    run docker pull "${VLLM_IMAGE:-rocm/vllm:rocm10.1.0_ubuntu24.04_py3.14-pytorch_2.13.0_vllm-0.29.0}" || warn "pull vLLM falló"
    run docker pull "${VIDEO_IMAGE:-rocm/pytorch:rocm10.2.0_ubuntu24.04_py3.12_pytorch_release_2.14.0}" || warn "pull video falló"
  fi
  # Pesos del modelo vLLM (Qwen3-Coder-30B-AWQ). Ajustar repo si se usa otro.
  if [[ ! -d "${MODELS_DIR}/QuantTrio__Qwen3-Coder-30B-A3B-Instruct-AWQ" && "$SKIP_PULL" != "1" ]]; then
    say "  descargando pesos Qwen3-Coder-30B-AWQ (~16 GB)"
    as_user "$PLATFORM/venv/bin/pip" install --no-input --quiet "huggingface_hub[cli]" >/dev/null || true
    as_user "$PLATFORM/venv/bin/python3" - <<'PY' || warn "descarga de pesos falló; hacerla manual"
import os
from huggingface_hub import snapshot_download
d = "/home/" + os.environ.get("SUDO_USER", "rlopez") + "/inneros/inneros_core/var/local_models/QuantTrio__Qwen3-Coder-30B-A3B-Instruct-AWQ"
snapshot_download(repo_id="QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ", local_dir=d)
PY
  fi
  # Pesos Wan2.1 para ComfyUI (3 archivos). Deben ir a las rutas exactas.
  if [[ ! -f "${VIDEO_DIR}/ComfyUI/models/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors" && "$SKIP_PULL" != "1" ]]; then
    say "  descargando pesos Wan2.1 T2V 1.3B + UMT5 + VAE (~9 GB)"
    run mkdir -p "${VIDEO_DIR}/ComfyUI/models/diffusion_models" "${VIDEO_DIR}/ComfyUI/models/text_encoders" "${VIDEO_DIR}/ComfyUI/models/vae"
    run curl -fL --retry 3 -o "${VIDEO_DIR}/ComfyUI/models/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors" \
      "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors" || warn "falló descarga UNET Wan2.1"
    run curl -fL --retry 3 -o "${VIDEO_DIR}/ComfyUI/models/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors" \
      "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors" || warn "falló descarga UMT5"
    run curl -fL --retry 3 -o "${VIDEO_DIR}/ComfyUI/models/vae/wan_2.1_vae.safetensors" \
      "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors" || warn "falló descarga VAE"
  fi
  # GPU switcher: unidad de usuario + horario por defecto.
  if [[ -f "${PLATFORM}/deploy/amd/install-gpu-scheduler.sh" ]]; then
    as_user bash "${PLATFORM}/deploy/amd/install-gpu-scheduler.sh" || warn "install-gpu-scheduler falló"
  else
    warn "falta deploy/amd/install-gpu-scheduler.sh"
  fi
fi

# =============================================================================
# 8. Commerce API (opcional en ambos nodos; backup_readonly en AMD por defecto)
# =============================================================================
say "[8/9] Commerce API (opcional)"
if [[ -d "$PLATFORM/inneros_commerce" ]]; then
  run mkdir -p "$COMMERCE_DIR/platform" "$COMMERCE_DIR/var" "$COMMERCE_DIR/backups"
  as_user rsync -a --delete --exclude __pycache__/ "$PLATFORM/inneros_commerce/" "$COMMERCE_DIR/platform/inneros_commerce/" || true
  as_user rsync -a "$PLATFORM/deploy/commerce-storefront/" "$COMMERCE_DIR/dist-commerce-storefront/" 2>/dev/null || true
  if [[ ! -x "$COMMERCE_VENV/bin/python3" ]]; then
    as_user python3 -m venv "$COMMERCE_VENV" || true
  fi
  if [[ "$DRY_RUN" != "1" && -x "$COMMERCE_VENV/bin/pip" ]]; then
    as_user "$COMMERCE_VENV/bin/pip" install --no-input --quiet fastapi uvicorn stripe pymongo cryptography python-dotenv >/dev/null 2>&1 || \
      warn "instalación de deps de commerce falló; revisar"
  fi
  ENV_COMMERCE="${COMMERCE_DIR}/commerce.env"
  if [[ ! -f "$ENV_COMMERCE" ]]; then
    run cp "$TEMPLATE" "$ENV_COMMERCE"
    if [[ "$DRY_RUN" != "1" ]]; then
      chmod 0600 "$ENV_COMMERCE"
      chown "$APP_USER:$APP_USER" "$ENV_COMMERCE"
    fi
    say "  creado $ENV_COMMERCE (0600)"
  fi
else
  warn "no existe $PLATFORM/inneros_commerce; omitir commerce"
fi

# =============================================================================
# 9. Verificación final
# =============================================================================
say "[9/9] verificación"
if [[ "$DRY_RUN" == "1" ]]; then
  say "dry-run completo. Sin cambios aplicados."
  exit 0
fi

as_user systemctl --user daemon-reload || true
echo
say "=== resumen del nodo ==="
echo "  rol        : $ROLE"
echo "  LAN IP     : $LAN_IP"
echo "  usuario    : $APP_USER"
echo "  plataforma : $PLATFORM (SHA $(cat "${PLATFORM}/.runtime_git_sha" 2>/dev/null || echo desconocido))"
echo "  .env       : $ENV_FILE"
if [[ "$ROLE" == "amd" ]]; then
  echo "  GPU        : $(ls /dev/kfd 2>/dev/null && echo 'kfd presente' || echo 'kfd AUSENTE')"
  echo "  vLLM URL   : http://127.0.0.1:8000/v1/models (arranca con el scheduler)"
  echo "  Video URL  : http://127.0.0.1:8188 (cuando el scheduler pone modo video)"
  echo "  Cambio manual de modo:"
  echo "    $PLATFORM/venv/bin/python3 $PLATFORM/deploy/amd/gpu_switch.py status"
  echo "    $PLATFORM/venv/bin/python3 $PLATFORM/deploy/amd/gpu_switch.py pin video --hours 2"
  echo "    $PLATFORM/venv/bin/python3 $PLATFORM/deploy/amd/gpu_switch.py pin chat --hours 2"
else
  echo "  Mongo      : $(docker ps --format '{{.Names}}' 2>/dev/null | grep -qx mongodb && echo 'contenedor up' || echo 'revisar')"
  echo "  MCP        : http://${LAN_IP}:8102/mcp"
  echo "  FastAPI    : http://${LAN_IP}:8101/status"
  echo "  Ollama     : http://127.0.0.1:11434 (relevo qwen2.5-coder:7b)"
  echo "  Playwright : $PLATFORM/venv/bin/python3 -c 'import playwright; print(\"ok\")'"
fi
echo
say "SIGUIENTE PASO OBLIGATORIO:"
echo "  1) Editar $ENV_FILE y poner las API keys del cliente (Gemini/OpenAI/etc.)."
echo "  2) Si es par de un nodo existente, poner RALFIA_PEER_* y MONGO_URI."
echo "  3) Cargar secretos de negocio en Owner Vault (owner_vault_store_secret) y respaldar"
echo "     /home/${APP_USER}/.config/ralfia/vault.key fuera del servidor."
echo "  4) Verificar: curl -s http://127.0.0.1:8000/v1/models  (AMD)"
echo "                curl -s http://127.0.0.1:8102/health   (Intel)"
echo
say "Bootstrap completo."
