# OPS ops_07029be4471d — MCP OAuth real y tool calling desde OpenCode/Qwen (P6 parcial)

**Estado:** OAuth real, `tools/list` y `tools/call` verificados; OpenCode conectado con **25 tools**; Qwen invocó `mcp_version` vía MCP. No implica certificación total P0–P10.

## Causas raíz corregidas

1. `INNEROS_MCP_ROUTER_KEY` estaba **vacío** en `~/data/ralfia/secrets/inneros-opencode.env`. OpenCode enviaba `X-API-Key` vacío; el router `:8250` usa `oauth_passthrough` y solo acepta `Authorization: Bearer`.
2. No había token OAuth activo para OpenCode. Se registró el cliente owner-authorized **InnerOS Development Studio (OpenCode)** (`ralfia_EBq6yxme5m6oMhJcn9Vyfsts`) con scopes `ralfia:read ralfia:write ralfia:agents` mediante `oauth_store` canónico y se emitió access+refresh token. Estado en `~/.config/inneros/devstudio-mcp-oauth.json` modo `0600`; access token materializado como `INNEROS_MCP_ROUTER_ACCESS_TOKEN` en `inneros-opencode.env` modo `0600`. Ningún valor se versiona ni se imprime.
3. OpenCode 2.6.6 negocia MCP con sonda moderna `server/discover` y timeout de 120 ms; el router/FastMCP habla protocolo legacy `2025-11-25`. Se fijó `"versionNegotiation": {"mode": "legacy"}` en el servidor MCP remoto.
4. `mcp.timeout: 120` se interpretaba como 120 ms para catálogo. Se configuró `{ "startup": 30000, "catalog": 30000, "execution": 120000 }` ms.

## Configuración aplicada

`platform/deploy/opencode/inneros-opencode.template.jsonc` y `~/.config/opencode/opencode.json`:

```jsonc
"mcp": {
  "timeout": { "startup": 30000, "catalog": 30000, "execution": 120000 },
  "servers": {
    "inneros_mcp_router": {
      "type": "remote",
      "versionNegotiation": { "mode": "legacy" },
      "url": "http://127.0.0.1:8250/router/mcp",
      "headers": { "Authorization": "Bearer {env:INNEROS_MCP_ROUTER_ACCESS_TOKEN}" }
    }
  }
}
```

Ruta: OpenCode → router local `:8250` (`oauth_passthrough`) → backend `inneros_compact :8112/mcp` → perfil `chatgpt_compact` de 25 tools. No se duplicó el catálogo ni se amplió la superficie a más de 25 tools en el perfil compacto.

## Script de ciclo de vida del token

`platform/scripts/inneros_devstudio_mcp_oauth.py`:

```bash
cd /home/rlopez/inneros/inneros_core/platform
export PYTHONPATH=.
# bootstrap inicial ya ejecutado con autorización del owner:
venv/bin/python3 <script> bootstrap --owner rlopez --write-env
# estado sin secretos:
venv/bin/python3 <script> status
# renovación real con refresh token + actualización env + reinicio controlado OpenCode:
venv/bin/python3 <script> refresh --write-env --restart-opencode
# el timer llama:
venv/bin/python3 <script> refresh --if-needed --window-hours 24 --write-env --restart-opencode
```

- Access TTL 7 días; refresh TTL 30 días. La renovación real se probó: nuevo access token válido, OpenCode reiniciado y reconectado con 25 tools. Si faltan >24 h para expirar, el servicio responde `refresh_skipped`.
- `inneros-devstudio-mcp-token-refresh.timer` activo cada 6 h (`00,06,12,18:17 UTC`, `Persistent=true`); `NextElapse` verificado. El servicio es oneshot y solo reinicia OpenCode cuando realmente renueva.
- Los archivos de secreto se escriben atómicamente con modo `0600`. El gateway SSO no recibe ni registra estos tokens.

## Evidencia real (2026-12-22 UTC)

- `GET /api/mcp` en OpenCode: `{"name":"inneros_mcp_router","status":{"status":"connected"}}`; log OpenCode: `mcp connected server=inneros_mcp_router tools=25`.
- Sin Authorization: `tools/list` → **401 authentication_required**.
- Con Bearer OAuth válido: `initialize` 200, `tools/list` 200 con **25 tools reales** (`a2a_status`, `get_coordination_live`, `capability_invoke`, `mcp_version`, …), `tools/call` `mcp_version` → `isError=false`, ~87 ms, `server_version=3.5.0`, `catalog_tool_count=25`, `runtime_tool_count=25`.
- **Qwen local dentro de OpenCode invocó la herramienta MCP real**: el modelo pidió `execute` → `tools["inneros_mcp_router"]["mcp_version"]({})`, salida `ok=true`, `outcome=succeeded`, y respondió `server_version=3.5.0`, `runtime_tool_count=25` (~12.6 s).
- Evidencia versionada: `platform/var/evidence/ops_07029be4471d_mcp_oauth_validation.json`.

## Limitaciones

- El router responde `405` a `DELETE` de sesión MCP; OpenCode registra un warning de limpieza de sesión, pero conexión, catálogo e invocación funcionan. Queda mejorar el cierre de sesión en el router.
- Scopes OAuth amplios de runtime; falta matriz fina por herramienta/proyecto y confirmaciones de acciones sensibles (P10).
- La renovación reinicia OpenCode de forma controlada cuando cambia el token; sesiones activas pueden requerir reconexión.
- Este avance cubre la parte MCP/P6. P1, P2 completo (ciclo iterativo edición+tests+commit), P3–P5, P7–P10 y pruebas B–J restantes siguen pendientes.
