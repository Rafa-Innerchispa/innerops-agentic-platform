#!/usr/bin/env bash
# Reduce MCP RAM footprint: optional profiles off unless explicitly enabled.
set -euo pipefail

ENABLE_QUOTEOPS="${INNEROS_MCP_QUOTEOPS_ENABLED:-0}"
ENABLE_ADMIN_CORE="${INNEROS_MCP_ADMIN_8102_ENABLED:-1}"

_disable() {
  local u="$1"
  systemctl --user disable --now "$u" 2>/dev/null || true
  echo "disabled $u"
}

_enable() {
  local u="$1"
  systemctl --user enable --now "$u" 2>/dev/null || true
  echo "enabled $u"
}

# P0 — always on
_enable ralfia-mcp-profile@chatgpt_compact.service
_enable ralfia-mcp-profile@ide_ops.service

if [[ "$ENABLE_QUOTEOPS" == "1" ]]; then
  _enable ralfia-mcp-profile@quoteops.service
else
  _disable ralfia-mcp-profile@quoteops.service
fi

if [[ "$ENABLE_ADMIN_CORE" == "1" ]]; then
  _enable ralfia-mcp.service
else
  echo "WARN: skipping disable ralfia-mcp.service (set INNEROS_MCP_ADMIN_8102_ENABLED=0 to stop :8102)"
fi

systemctl --user daemon-reload
echo "OK mcp_footprint_tiers quoteops=$ENABLE_QUOTEOPS admin8102=$ENABLE_ADMIN_CORE"