#!/usr/bin/env bash
# Expose commerce staging on Tailscale HTTPS (default :8168).
set -euo pipefail
PORT="${COMMERCE_STAGING_PORT:-8168}"
exec tailscale serve --bg --https=443 "http://127.0.0.1:${PORT}"