#!/usr/bin/env bash
# Pull canonical main → SHA-pinned runtime on Intel, rsync mirror to AMD, optional service refresh.
set -euo pipefail

PLATFORM="${INNEROS_PLATFORM_ROOT:-/home/rlopez/inneros/inneros_core/platform}"
CLONE="${INNEROS_PLATFORM_DEPLOY_CLONE:-/home/rlopez/inneros/inneros_core/var/deploy-clones/innerops-agentic-platform-main}"
AMD="${INNEROS_AMD_SSH:-rlopez@192.168.1.5}"
RUN_MIRROR="${INNEROS_FLEET_MIRROR_HA:-0}"
ROLE="${INNEROS_NODE_ROLE:-intel}"

if [[ ! -d "$CLONE/.git" ]]; then
  echo "BLOCKED: deploy clone missing: $CLONE" >&2
  exit 4
fi

cd "$CLONE"
git fetch origin main
git checkout main
git pull --ff-only origin main
HEAD="$(git rev-parse HEAD)"
echo "FLEET_SOURCE_SHA=$HEAD"

# This runs every five minutes. Re-applying an identical tree restarted the
# Temporal worker and MCP each time (229 worker restarts on 2026-12-31) and wrote
# a backup per run, so an unchanged fleet must be a no-op.
SERVICES_SHA_FILE="$(dirname "$CLONE")/.fleet_services_sha"

tree_matches() {
  local dest="$1" directory changes
  for directory in inneros_core_runtime scripts systemd deploy tests; do
    changes="$(rsync -rcni --exclude='.env' --exclude='venv/' --exclude='var/' \
      --exclude='__pycache__/' --exclude='*.pyc' \
      "$CLONE/platform/$directory/" "$dest/$directory/")" || return 1
    if grep -qE '^[<>]f' <<<"$changes"; then return 1; fi
  done
}

amd_matches() {
  # An unreachable peer is the degraded mode below, not a reason to re-sync Intel.
  ssh -o BatchMode=yes -o ConnectTimeout=8 "$AMD" "exit 0" 2>/dev/null || return 0
  [[ "$(ssh -o BatchMode=yes "$AMD" "cat '${PLATFORM}/.runtime_git_sha'" 2>/dev/null)" == "$HEAD" ]] || return 1
  tree_matches "${AMD}:${PLATFORM}"
}

if [[ "$(cat "$PLATFORM/.runtime_git_sha" 2>/dev/null)" == "$HEAD" \
   && "$(cat "$SERVICES_SHA_FILE" 2>/dev/null)" == "$HEAD" ]] \
   && tree_matches "$PLATFORM" && amd_matches; then
  # Still recovers a hung MCP; it only restarts on a failed probe.
  "$PLATFORM/venv/bin/python3" "$PLATFORM/scripts/refresh_mcp_profile.py" || true
  echo "FLEET_NOOP SHA=$HEAD"
  exit 0
fi

export INNEROS_PLATFORM_GIT="$CLONE/platform"
export INNEROS_PLATFORM_RUNTIME="$PLATFORM"
bash "$CLONE/platform/scripts/sync_platform_runtime_from_git.sh" --apply --expected-sha "$HEAD"

RSYNC_EX=(
  --exclude venv/
  --exclude __pycache__/
  --exclude .env
  --exclude .git/
  --exclude data/
)
if ssh -o BatchMode=yes -o ConnectTimeout=8 "$AMD" "exit 0" 2>/dev/null; then
  echo "FLEET_RSYNC → ${AMD}:${PLATFORM}"
  rsync -az "${RSYNC_EX[@]}" "$PLATFORM/" "${AMD}:${PLATFORM}/"
  ssh -o BatchMode=yes "$AMD" "printf '%s\n' '$HEAD' > '${PLATFORM}/.runtime_git_sha'"
  AMD_SHA="$(ssh -o BatchMode=yes "$AMD" "cat '${PLATFORM}/.runtime_git_sha' 2>/dev/null" || true)"
  if [[ -n "$AMD_SHA" && "$AMD_SHA" != "$HEAD" ]]; then
    echo "FLEET_AMD_SHA_MISMATCH intel=$HEAD amd=$AMD_SHA" >&2
    exit 6
  fi
  echo "FLEET_AMD_SHA_OK $HEAD"
else
  echo "FLEET_AMD_SKIP peer unreachable (Intel-only degrade mode; runtime SHA still pinned on Intel)"
fi

if [[ "$RUN_MIRROR" == "1" ]]; then
  export INNEROS_NODE_ROLE="$ROLE"
  bash "$PLATFORM/scripts/deploy_platform_mirror_ha.sh"
else
  export INNEROS_NODE_ROLE=intel
  "$PLATFORM/scripts/ensure_systemd_user_units.sh" >/dev/null
  bash "$PLATFORM/scripts/ensure_repo_forge_timers.sh" >/dev/null || true
  INNEROS_MCP_QUOTEOPS_ENABLED="${INNEROS_MCP_QUOTEOPS_ENABLED:-0}" \
    bash "$PLATFORM/scripts/ensure_mcp_footprint_tiers.sh" >/dev/null || true
  "$PLATFORM/scripts/apply_canonical_temporal_worker.sh" >/dev/null
  systemctl --user enable --now inneros-telegram-ops-poll.service 2>/dev/null || true
  "$PLATFORM/venv/bin/python3" "$PLATFORM/scripts/refresh_mcp_profile.py"
  if ssh -o BatchMode=yes -o ConnectTimeout=8 "$AMD" "exit 0" 2>/dev/null; then
    ssh -o BatchMode=yes "$AMD" "export INNEROS_NODE_ROLE=amd; cd '$PLATFORM' && ./scripts/ensure_systemd_user_units.sh && ./scripts/apply_canonical_temporal_worker.sh && '$PLATFORM/venv/bin/python3' '$PLATFORM/scripts/refresh_mcp_profile.py'"
  fi
fi

# These import the runtime once at start. Without a reload they keep enforcing the
# previous policy for days while .runtime_git_sha claims the new one is live.
RELOAD_UNITS="ralfia-mcp.service ralfia-mcp-profile@ide_ops.service \
  ralfia-external-repair-agent.service ralfia-coordination-daemon.service \
  inneros-owner-push.service inneros-mobile-approvals.service \
  inneros-telegram-ops-poll.service inneros-alexa-announce-queue.service"
for unit in $RELOAD_UNITS; do
  systemctl --user try-restart "$unit" || echo "FLEET_RELOAD_FAILED intel $unit" >&2
done
if ssh -o BatchMode=yes -o ConnectTimeout=8 "$AMD" "exit 0" 2>/dev/null; then
  ssh -o BatchMode=yes "$AMD" "for unit in $RELOAD_UNITS; do systemctl --user try-restart \"\$unit\" || echo \"FLEET_RELOAD_FAILED amd \$unit\" >&2; done"
fi
printf '%s\n' "$HEAD" >"$SERVICES_SHA_FILE"

echo "FLEET_SYNC_OK SHA=$HEAD"
