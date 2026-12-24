#!/usr/bin/env bash
# Stop Tier-2 hackathon / eval stacks that should not run 24/7 (keep git/static only).
# Does NOT remove volumes or delete repos.
set -euo pipefail

MODE="${1:-status}"

stop_fm_eval() {
  local proj
  proj="$(docker ps --filter name=fm__l10n-ec-eval --format '{{index .Labels "com.docker.compose.project"}}' 2>/dev/null | head -1)"
  local wd
  wd="$(docker inspect fm__l10n-ec-eval__frappe --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' 2>/dev/null || true)"
  if [[ -z "$wd" || ! -f "$wd/docker-compose.yml" && ! -f "$wd/compose.yaml" ]]; then
    echo "fm__l10n-ec-eval: compose dir not found (already stopped?)"
    docker ps --filter name=fm__l10n-ec-eval --format '{{.Names}}' | xargs -r docker stop 2>/dev/null || true
    return 0
  fi
  echo "Stopping fm__l10n-ec-eval in $wd"
  (cd "$wd" && docker compose stop) || docker stop $(docker ps -q --filter name=fm__l10n-ec-eval) 2>/dev/null || true
}

comfy_status() {
  if pgrep -f 'comfyui-venv/bin/python main.py' >/dev/null; then
    echo "comfyui: running on host (consider AMD or INNEROS_COMFYUI_ON_INTEL=0)"
  else
    echo "comfyui: not running"
  fi
}

case "$MODE" in
  status)
    docker ps --filter name=fm__ --format 'table {{.Names}}\t{{.Status}}' 2>/dev/null || echo "no fm__ containers"
    comfy_status
    ;;
  stop)
    stop_fm_eval
  ;;
  *)
    echo "Usage: $0 [status|stop]" >&2
    exit 2
    ;;
esac