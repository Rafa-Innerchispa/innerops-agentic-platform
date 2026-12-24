#!/usr/bin/env bash
# Stop Tier-2 hackathon / eval stacks that should not run 24/7 (keep git/static only).
# Does NOT remove volumes or delete repos.
set -euo pipefail

MODE="${1:-status}"

stop_fm_eval() {
  local ids names wd
  names="$(docker ps --filter name=fm__l10n-ec-eval --format '{{.Names}}' 2>/dev/null || true)"
  if [[ -z "$names" ]]; then
    echo "fm__l10n-ec-eval: no running containers"
    return 0
  fi
  wd="$(docker inspect fm__l10n-ec-eval__frappe --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' 2>/dev/null || true)"
  if [[ -n "$wd" ]] && { [[ -f "$wd/docker-compose.yml" ]] || [[ -f "$wd/compose.yaml" ]]; }; then
    echo "Stopping fm__l10n-ec-eval via compose in $wd"
    (cd "$wd" && docker compose stop) && return 0
  fi
  echo "Stopping fm__l10n-ec-eval containers (compose dir missing; docker stop by name)"
  ids="$(docker ps -q --filter name=fm__l10n-ec-eval 2>/dev/null || true)"
  [[ -n "$ids" ]] && docker stop $ids
}

comfy_status() {
  if pgrep -f 'comfyui-venv/bin/python main.py' >/dev/null; then
    echo "comfyui: running on host (consider AMD or INNEROS_COMFYUI_ON_INTEL=0)"
  else
    echo "comfyui: not running"
  fi
}

timers_off() {
  systemctl --user disable --now ralfia-hackathon-scan.timer 2>/dev/null || true
  systemctl --user disable --now ralf-hackathon-autopilot.service 2>/dev/null || true
  echo "hackathon timers/autopilot: disabled (re-enable manually for a mission)"
}

case "$MODE" in
  status)
    docker ps --filter name=fm__ --format 'table {{.Names}}\t{{.Status}}' 2>/dev/null || echo "no fm__ containers"
    comfy_status
    systemctl --user is-active ralfia-hackathon-scan.timer ralf-hackathon-autopilot.service 2>/dev/null || true
    ;;
  stop)
    stop_fm_eval
    timers_off
    ;;
  timers-off)
    timers_off
    ;;
  *)
    echo "Usage: $0 [status|stop|timers-off]" >&2
    exit 2
    ;;
esac