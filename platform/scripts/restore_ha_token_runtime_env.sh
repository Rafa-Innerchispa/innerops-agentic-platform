#!/usr/bin/env bash
# Append Home Assistant vars to runtime .env if missing (does not print secrets).
set -eu

RT="${INNEROS_PLATFORM_RUNTIME:-/home/rlopez/inneros/inneros_core/platform}"
ENV="$RT/.env"
SOURCES=(
  "/home/rlopez/GhostBridge-privado/ha.env"
  "/home/rlopez/inneros/inneros_core/backups/env-pre-wifi-apply-20260822T184211Z.env"
)
VARS='HOME_ASSISTANT_URL|HOME_ASSISTANT_TOKEN|HA_URL|HA_TOKEN'

has_token() {
  grep -qE '^(HOME_ASSISTANT_TOKEN|HA_TOKEN)=' "$ENV" 2>/dev/null
}

touch "$ENV"
chmod 600 "$ENV"
if has_token; then
  echo "HA_TOKEN_ALREADY_PRESENT"
  exit 0
fi

for src in "${SOURCES[@]}"; do
  [[ -f "$src" ]] || continue
  block=$(grep -E "^(${VARS})=" "$src" || true)
  if [[ -n "$block" ]]; then
    echo "# restored HA from $(basename "$src") $(date -u +%Y-%m-%dT%H%MZ)" >>"$ENV"
    echo "$block" >>"$ENV"
    echo "RESTORED_FROM=$src"
    exit 0
  fi
done

echo "BLOCKED: no HA token source found" >&2
exit 4