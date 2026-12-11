#!/usr/bin/env bash
# Install user-level probe timer on AMD (does not perform MFA login).
set -euo pipefail
DIR="$HOME/.config/systemd/user"
mkdir -p "$DIR"
PROBE="/home/rlopez/innerops-agentic-platform/platform/scripts/inneros-aws-session-probe.sh"
chmod +x "$PROBE"
cat >"$DIR/inneros-aws-login-keepalive.service" <<EOF
[Unit]
Description=Probe InnerOS MSP AWS login/role chain (read-only)

[Service]
Type=oneshot
ExecStart=$PROBE
StandardOutput=append:/home/rlopez/.local/state/inneros-msp/aws-session-probe.log
StandardError=append:/home/rlopez/.local/state/inneros-msp/aws-session-probe.log
EOF
cat >"$DIR/inneros-aws-login-keepalive.timer" <<EOF
[Unit]
Description=Probe InnerOS MSP AWS session chain every 12 minutes

[Timer]
OnBootSec=3min
OnUnitActiveSec=12min
Persistent=true

[Install]
WantedBy=timers.target
EOF
mkdir -p "$HOME/.local/state/inneros-msp"
chmod 700 "$HOME/.local/state/inneros-msp"
systemctl --user daemon-reload
systemctl --user enable --now inneros-aws-login-keepalive.timer
systemctl --user start inneros-aws-login-keepalive.service || true
echo "keepalive_timer=$(systemctl --user is-active inneros-aws-login-keepalive.timer)"