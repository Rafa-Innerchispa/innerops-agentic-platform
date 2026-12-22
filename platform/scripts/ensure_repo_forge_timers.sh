#!/usr/bin/env bash
# Install and enable repo-forge + GitLab sovereignty timers (Intel-primary).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
ROLE="${INNEROS_NODE_ROLE:-intel}"
mkdir -p "$DEST"

if hostname 2>/dev/null | grep -qi amd; then
  echo "SKIP_REPO_FORGE_TIMERS node=amd (ContributorOps tick runs on Intel; code mirrored via fleet rsync)"
  exit 0
fi
if [[ "$ROLE" == "amd" ]]; then
  echo "SKIP_REPO_FORGE_TIMERS INNEROS_NODE_ROLE=amd"
  exit 0
fi

UNITS=(
  inneros-gitlab-contributorops-autonomous.service
  inneros-gitlab-contributorops-autonomous.timer
  inneros-repo-gitlab-sync.service
  inneros-repo-gitlab-sync.timer
)
for u in "${UNITS[@]}"; do
  src="$ROOT/systemd/user/$u"
  [[ -f "$src" ]] || { echo "missing unit: $src" >&2; exit 1; }
  install -m 0644 "$src" "$DEST/$u"
  echo "installed $DEST/$u"
done
systemctl --user daemon-reload
systemctl --user enable --now inneros-gitlab-contributorops-autonomous.timer
systemctl --user enable --now inneros-repo-gitlab-sync.timer
systemctl --user list-timers inneros-gitlab-contributorops-autonomous.timer inneros-repo-gitlab-sync.timer --no-pager || true
echo "OK repo_forge_timers intel"