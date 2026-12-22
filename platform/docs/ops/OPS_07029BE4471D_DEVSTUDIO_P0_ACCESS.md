# OPS ops_07029be4471d — InnerOS Development Studio: acceso gráfico privado (P0)

**Estado:** P0 PARCIAL — acceso gráfico operativo y comprobado desde Windows (LAN, IP Tailscale y HTTPS tailnet-only). No es certificación total P0–P10.
**Fecha:** 2026-12-22 (UTC) · **Responsable:** Codex · **Autorizado por:** Rafael López (CEO InnerChispa).
**Sustituye como responsable de ejecución a:** `ops_78b2bac33edd` (Cursor, failed rev14). La OPS anterior queda `superseded_by=ops_07029be4471d`; no hay ejecución concurrente conocida. Commit checkpoint reutilizado: `9461453698e5d17526e906f2624897902b632245`.

## 1. Recuperación y reconciliación

- Worktree real previo: `.../worktrees/Rafa-Innerchispa__innerops-agentic-platform/cursor__ops-78b2bac33edd` (rama `cursor/ops-78b2bac33edd`, no publicada; `origin/main=30d11a1b`).
- El otro directorio `cursor__78b2bac33edd` no contiene el commit de la entrega; no se usó.
- Cambios locales previos: solo CRLF/LF (`git diff --ignore-cr-at-eol` = 0 líneas semánticas). No había avances posteriores a `2026-12-22T04:04:27Z`.
- Evidencia previa `ops_78b2bac33edd_stack_validation.json` declaraba `ok=true` pese a MCP OAuth fallido (`needs_auth`) y `qwen_iterative.skipped=true`; **no se acepta como certificación**.
- Transferencia registrada: nueva OPS `ops_07029be4471d` (Temporal `ops_task:ops_07029be4471d`, `assignee=codex`, `supersedes_task_id=ops_78b2bac33edd`, `do_not_auto_dispatch=true`); mensajes durables `msg_f4c54911094183a5` (handoff a Cursor), `msg_cbafb15a8adb7ef8` (checkpoint a Codex); `msg_d2a09698f598942e` marcado consumed por Codex. Se continúa sobre el mismo commit/worktree en rama `codex/ops-07029be4471d`.

## 2. Causa raíz del acceso roto

1. `inneros-opencode-intel.service` usaba `Type=simple` con `ExecStart=opencode service start`. En OpenCode v2.6.6 `service start` hace daemonize y termina; systemd daba la unidad por muerta y `ExecStop`/limpieza mataba el servidor real. Resultado: `:8787` no escuchaba desde las 04:02 UTC y el proxy `:8788` devolvía 401/vacío.
2. El proxy anterior solo aceptaba `Authorization: Bearer` o `X-InnerOS-Owner-Token`; un navegador normal nunca podía autenticarse. Además bufferizaba respuestas, rompiendo SSE/WebSocket.

## 3. Solución desplegada

| Componente | Cambio |
|---|---|
| `platform/systemd/user/inneros-opencode-intel.service` | `ExecStart=opencode serve --service --hostname 127.0.0.1 --port 8787`, primer plano, `Restart=on-failure`. OpenCode sigue solo en loopback. |
| `platform/scripts/inneros_opencode_owner_proxy.py` | Reemplazado por gateway `aiohttp` v2.0. Inyecta la credencial Basic de OpenCode leída de `~/.config/opencode/service.json`; nunca la expone ni la registra. |
| `platform/systemd/user/inneros-opencode-owner-proxy.service` | Ejecuta gateway con venv core, binds `192.168.1.4,100.94.99.12,127.0.0.1:8788`, `Restart=always`. |
| Tailscale Serve | `tailscale serve --bg --https=8789 http://127.0.0.1:8788` (solo tailnet, certificado TLS válido). No se tocó la asignación existente del puerto 8451. |

### URLs privadas

- LAN: `http://192.168.1.4:8788` → 303 a `/login`, formulario, tras login UI OpenCode completa.
- Tailscale IP: `http://100.94.99.12:8788`.
- Tailscale HTTPS (tailnet-only): `https://ralphi-ia-intel.tailea0e01.ts.net:8789`.
- Upstream interno: `http://127.0.0.1:8787` (nunca se publica).

### Autenticación y sesiones

- Login contra usuarios canónicos InnerOS (`hackathon_autopilot.users`) con `oauth_store.verify_and_upgrade_password` (scrypt; auto-upgrade legacy).
- Sesión central en `oauth_store.create_sso_session`; cookie `inneros_devstudio_session` `HttpOnly`, `SameSite=Lax`, `Path=/`, `Max-Age=43200` (12 h configurable), `Secure` automático bajo HTTPS/forwarded proto.
- Logout `GET /__inneros/logout` + `POST` con token CSRF; revoca la sesión central (`oauth_store.revoke_sso_session`). Replay de cookie antigua devuelve 401.
- Límite de intentos fallidos por IP: 5 en 300 s → 429 con `Retry-After`. Delay de 250 ms en fallo. Mensajes de error genéricos.
- Página login con CSP estricta, `X-Frame-Options: DENY`, `nosniff`, `no-store`, `no-referrer`; sin recursos externos.
- `next` saneado: solo rutas locales; `//evil.example` se normaliza a `/`.

### RBAC inicial (fail-closed)

- `admin` (y owner `rlopez` por env): acceso completo a APIs OpenCode tras autenticar.
- `tech`: acceso al studio, pero denegado a `/api/credential`, `/api/experimental/secret`, `/api/integration` y mutaciones de configuración.
- `viewer`/`user` y roles desconocidos: sin acceso al studio por defecto (login 403). El código contiene política read-only conservadora si se habilitan explícitamente en `INNEROS_DEVSTUDIO_ALLOWED_ROLES`.
- Cada denegación RBAC queda auditada en journal (`event=rbac_denied`). No se registran contraseñas, cookies ni cabeceras.

### Proxy HTTP/streaming

- Reenvía métodos HTTP y cuerpos en streaming; `auto_decompress=False`; preserva contenido y cabeceras salvo hop-by-hop/Set-Cookie interno.
- SSE/NDJSON sin buffering (`/api/event` con `sock_read=None`).
- WebSocket genérico cliente↔upstream con heartbeat/autoping; usado por terminales PTY. Sin cookie válida → 401 antes del upgrade.
- `GET /healthz` público sin secretos: 200 solo si gateway y upstream `/api/info` están OK; 503 si no.

## 4. Evidencia real (cliente Windows PCDLAP01, distinto de Intel)

- **LAN `http://192.168.1.4:8788`:** 30/30 checks, exit 0 (`p0_windows_gateway_results.json`).
- **Tailscale IP `http://100.94.99.12:8788`:** 30/30 checks, exit 0.
- **HTTPS tailnet:** `GET https://ralphi-ia-intel.tailea0e01.ts.net:8789/healthz` con `curl --resolve ...:100.94.99.12` → HTTP 200, `ssl_verify_result=0`, `remote_ip=100.94.99.12`. El resolver Windows de este cliente no resolvió MagicDNS; el acceso por IP Tailscale sí funciona.
- **Streaming/WebSocket:** 7/7 checks, exit 0. SSE `/api/event` respondió `200 text/event-stream` y entregó `server.connected` + eventos incrementales en ~1.5 s. PTY `/api/pty` creado vía gateway; WebSocket autenticado `/api/pty/{id}/connect` hizo round-trip `echo OPS_WS_GATEWAY_OK_07029BE4` (3 frames: texto/binario/texto); WebSocket sin cookie rechazado 401; PTY eliminado 204.
- **Navegador real Windows:** Google Chrome headless (Playwright) abrió LAN, mostró login InnerOS, autenticó y renderizó OpenCode con selector `Qwen3 Coder 30B AWQ Medium`, sin errores de consola ni de página. Capturas: `outputs/evidence/p0_01_login_windows.png`, `outputs/evidence/p0_02_studio_windows.png`.
- **Qwen/OpenCode (parcial P2):** `/api/model` vía gateway lista `qwen3-coder-30b`, provider `inneros-qwen`, `status=active`, `capabilities.tools=true`; UI lo muestra seleccionado. Además, mediante API loopback de OpenCode contra vLLM AMD por el túnel: (1) inferencia real texto → `INNEROS_OK`, `finish=stop`, 4 tokens salida, ~2 s; (2) tool call nativo `shell` → ejecutó `printf OPS_QWEN_TOOL_OK_07029BE4`, `exit=0`, salida verificada y respuesta final del asistente igual al marcador, `outcome=succeeded`, ~4 s. Evidencia: `platform/var/evidence/ops_07029be4471d_qwen_runtime_probe.json`. **No** demuestra aún el ciclo agéntico completo con edición de repo, tests, corrección y commit (Prueba B pendiente).
- **MCP (actualización P6):** resuelto OAuth real. OpenCode `/api/mcp` → `connected`, 25 tools; `tools/call mcp_version` real OK; Qwen invocó la tool MCP vía OpenCode. Ver `OPS_07029BE4471D_MCP_OAUTH.md` y `ops_07029be4471d_mcp_oauth_validation.json`. Scopes finos por herramienta/proyecto siguen en P10.

Evidencia versionable: `platform/var/evidence/ops_07029be4471d_p0_gateway_validation.json`.

## 5. Operación y recuperación

```bash
# Estado / logs
systemctl --user status inneros-opencode-intel.service inneros-opencode-owner-proxy.service --no-pager
journalctl --user -u inneros-opencode-owner-proxy.service -n 100 --no-pager
curl -fsS http://192.168.1.4:8788/healthz

# Reinicio controlado (no toca AMD/vLLM)
systemctl --user restart inneros-opencode-intel.service
systemctl --user restart inneros-opencode-owner-proxy.service

# Tailscale HTTPS (solo tailnet)
tailscale serve status
# desactivar únicamente el puerto nuevo si fuera necesario:
tailscale serve --https=8789 off
```

- Si OpenCode rota su contraseña en `service.json`, el gateway la relee en cada petición; no hay que reiniciar el proxy.
- Si el upstream cae, `/healthz` → 503 y APIs → 502; el proxy sigue activo y se recupera al volver OpenCode.
- Rollback de código: volver al commit `94614536` restaura el proxy bearer antiguo (no recomendado; no ofrece login navegador).
- No se reinició AMD, vLLM, Temporal ni CreatorCore. No se descargaron modelos. No hubo gasto externo.

## 6. Limitaciones pendientes (no certificado)

- P1 editor visual code-server/terminal completo/LSP/Git UX, P2 ciclo agéntico iterativo Qwen con edición de repo+tests+corrección+commit (solo inferencia y tool call aislado demostrados), P3 navegación autónoma con formularios sandbox/control humano visible, P4 CreatorCore, P5 documentos, P6 OAuth MCP real, P7 proveedores/Nexus, P8 continuidad entre proveedores, P9 UI unificada, P10 seguridad multiusuario completa: **pendientes**.
- El login reutiliza usuarios y sesiones InnerOS; federación OIDC completa de OpenCode, permisos por proyecto y por herramienta, aislamiento multiusuario de workspaces y cuotas de recursos requieren trabajo adicional.
- HTTPS directo en LAN requeriría certificado confiable; por ahora LAN es HTTP privado y HTTPS se ofrece vía Tailscale Serve tailnet-only.
- El acceso a terminal/archivos lo controla hoy el rol a nivel de gateway/OpenCode; no existe aún sandbox por proyecto para usuarios no confiables.
