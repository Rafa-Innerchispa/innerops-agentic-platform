#!/usr/bin/env bash
# Install InnerOS coordination systemd user units from git and enable timers.
# Run after: git fetch && git reset --hard origin/main && scripts/sync_platform_runtime_from_git.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$DEST"

UNITS=(
  inneros-ha-liveness.service
  inneros-ha-liveness.timer
  inneros-cursor-headless-autopilot.service
  inneros-cursor-headless-autopilot.timer
  inneros-interactive-provider-autopilot.service
  inneros-interactive-provider-autopilot.timer
  inneros-cursor-inbox-consumer.service
  inneros-cursor-inbox-consumer.timer
  inneros-ag25-project-cycle.service
  inneros-ag25-project-cycle.timer
  inneros-coordination-cycle.service
  inneros-coordination-cycle.timer
  inneros-execution-resource-audit.service
  inneros-execution-resource-audit.timer
  inneros-platform-fleet-sync.service
  inneros-platform-fleet-sync.timer
  inneros-gitlab-contributorops-autonomous.service
  inneros-gitlab-contributorops-autonomous.timer
  inneros-repo-gitlab-sync.service
  inneros-repo-gitlab-sync.timer
  inneros-ecosystem-self-heal.service
  inneros-ecosystem-self-heal.timer
  inneros-cloud-continuity-export.service
  inneros-cloud-continuity-export.timer
  inneros-ops-remediation.service
  inneros-ops-remediation.timer
  inneros-ops-remediation-drainer.service
  inneros-ops-remediation-drainer.timer
  inneros-ops-independent-reviewer.service
  inneros-ops-independent-reviewer.timer
  inneros-coordination-owner-summary.service
  inneros-coordination-owner-summary.timer
  inneros-telegram-ops-poll.service
  inneros-temporal-worker.service
  ralfia-external-repair-agent.service
)

for u in "${UNITS[@]}"; do
  src="$ROOT/systemd/user/$u"
  if [[ ! -f "$src" ]]; then
    echo "missing unit in git: $src" >&2
    exit 1
  fi
  install -m 0644 "$src" "$DEST/$u"
  echo "installed $DEST/$u"
done

systemctl --user daemon-reload

TIMERS=(
  inneros-ha-liveness.timer
  inneros-cursor-headless-autopilot.timer
  inneros-interactive-provider-autopilot.timer
  inneros-cursor-inbox-consumer.timer
  inneros-coordination-cycle.timer
  inneros-execution-resource-audit.timer
  inneros-ecosystem-self-heal.timer
  inneros-cloud-continuity-export.timer
  inneros-ops-remediation.timer
  inneros-ops-remediation-drainer.timer
  inneros-ops-independent-reviewer.timer
  inneros-coordination-owner-summary.timer
)

# Dev Swarm AG-25 cycle: primary on AMD; optional on Intel via INNEROS_ENABLE_AG25_TIMER=1
if [[ "${INNEROS_ENABLE_AG25_TIMER:-auto}" == "1" ]]; then
  TIMERS+=(inneros-ag25-project-cycle.timer)
elif [[ "${INNEROS_ENABLE_AG25_TIMER:-auto}" == "0" ]]; then
  :
elif hostname | grep -qi amd; then
  TIMERS+=(inneros-ag25-project-cycle.timer)
fi

for t in "${TIMERS[@]}"; do
  systemctl --user enable --now "$t"
  systemctl --user restart "$t" 2>/dev/null || true
  echo "enabled $t"
done

# Intel-primary: fleet pull + repo forja (evitar doble tick en AMD)
if hostname 2>/dev/null | grep -qi amd || [[ "${INNEROS_NODE_ROLE:-}" == "amd" ]]; then
  echo "skip intel-primary timers on amd"
  systemctl --user disable --now inneros-platform-fleet-sync.timer 2>/dev/null || true
  systemctl --user disable --now inneros-gitlab-contributorops-autonomous.timer 2>/dev/null || true
  systemctl --user disable --now inneros-repo-gitlab-sync.timer 2>/dev/null || true
else
  systemctl --user enable --now inneros-platform-fleet-sync.timer
  bash "$ROOT/scripts/ensure_repo_forge_timers.sh" || true
fi

if systemctl --user cat ralfia-external-repair-agent.service >/dev/null 2>&1; then
  systemctl --user enable --now ralfia-external-repair-agent.service || true
  systemctl --user restart ralfia-external-repair-agent.service || true
  echo "enabled ralfia-external-repair-agent.service"
fi

systemctl --user list-timers "${TIMERS[@]}" --no-pager || true
echo "coordination timers installed from $ROOT"
