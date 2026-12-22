#!/usr/bin/env bash
# Install/configure OpenCode on Intel — reuse tunnel + MCP router; secrets via env file.
set -euo pipefail

OPENCODE_BIN="${HOME}/.opencode/bin/opencode"
TEMPLATE_DIR="$(cd "$(dirname "$0")/../deploy/opencode" && pwd)"
CONFIG_DIR="${HOME}/.config/opencode"
SECRETS_FILE="${INNEROS_OPENCODE_ENV_FILE:-${HOME}/data/ralfia/secrets/inneros-opencode.env}"
WORKTREE_ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"

if [[ ! -x "${OPENCODE_BIN}" ]]; then
  curl -fsSL https://opencode.ai/install | bash
fi

mkdir -p "${CONFIG_DIR}" "$(dirname "${SECRETS_FILE}")"
if [[ ! -f "${CONFIG_DIR}/opencode.json" ]]; then
  cp "${TEMPLATE_DIR}/inneros-opencode.template.jsonc" "${CONFIG_DIR}/opencode.json"
fi

if [[ ! -f "${SECRETS_FILE}" ]]; then
  TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  cat >"${SECRETS_FILE}" <<EOF
# Materialize from owner vault in production — never commit.
INNEROS_OPENCODE_OWNER_TOKEN=${TOKEN}
INNEROS_VLLM_API_KEY=local-inneros
INNEROS_MCP_ROUTER_KEY=
EOF
  chmod 600 "${SECRETS_FILE}"
  echo "Created ${SECRETS_FILE} (set INNEROS_MCP_ROUTER_KEY from vault MCP_API_KEY)"
fi

"${OPENCODE_BIN}" service set port 8787
"${OPENCODE_BIN}" service start || true

UNIT_SRC="$(dirname "$0")/../systemd/user"
for u in inneros-opencode-intel.service inneros-opencode-owner-proxy.service; do
  install -m 0644 "${UNIT_SRC}/${u}" "${HOME}/.config/systemd/user/${u}"
done

# Owner proxy script path: prefer workspace checkout; override INNEROS_OPENCODE_PROXY_SCRIPT if needed.
PROXY_SCRIPT="${INNEROS_OPENCODE_PROXY_SCRIPT:-${WORKTREE_ROOT}/platform/scripts/inneros_opencode_owner_proxy.py}"
if [[ -f "${PROXY_SCRIPT}" ]]; then
  sed -i "s|inneros_opencode_owner_proxy.py|$(basename "${PROXY_SCRIPT}")|" "${HOME}/.config/systemd/user/inneros-opencode-owner-proxy.service" 2>/dev/null || true
fi

systemctl --user daemon-reload
systemctl --user enable --now inneros-opencode-intel.service
systemctl --user enable --now inneros-opencode-owner-proxy.service || true

echo "OpenCode loopback: http://127.0.0.1:8787"
echo "LAN owner proxy:    http://192.168.1.4:8788 (Authorization: Bearer <INNEROS_OPENCODE_OWNER_TOKEN>)"