> **2026-12-22 — SUPERSEDED by Codex ops_07029be4471d.** See OPS_07029BE4471D_DEVSTUDIO_P0_ACCESS.md. The bearer-only proxy described below was replaced by an InnerOS SSO browser gateway.
# ops_78b2bac33edd — OpenCode + Qwen vLLM + Playwright (privado Intel)

**Modelo de ejecución:** composer-2.5-fast (bootstrap Cursor). **Inferencia:** Qwen local vía túnel AMD (`127.0.0.1:18000`).  
**Sin** merge/deploy producción, **sin** tocar GPU switch ni reiniciar vLLM en AMD.

## Inventario (reutilizar antes de instalar)

| Componente | Intel (ralphi-ia-ver-10) | Notas |
|------------|---------------------------|-------|
| Dev Swarm / AG-25 | `inneros-ag25-project-cycle.service` | Ciclo guardian + scheduler |
| OpenCode | `~/.opencode/bin/opencode` v2.6.6 | Servicio loopback **:8787** |
| Qwen vLLM | Túnel `inneros-amd-vllm-tunnel` → `:18000` | Modelo `QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ` |
| MCP gateway | `:8250` router, `:8112` chatgpt_compact (25 tools) | Sin ampliar superficie pública |
| Playwright AG-55 | FastAPI `:8101`, perfiles en `data/ralfia/browser_ops/profiles` | Human-in-the-loop vía `browser_session_*` |
| bolt.diy studio | `:8771` loopback | Sandbox web para capturas |
| code-server | No instalado | — |
| Kubernetes | Cliente `kubectl` 1.62; cluster no verificado en Intel | — |
| Nexus (2º puesto FlashOps) | `flashops/service/lanes.py` | **Deshabilitado** sin `FIREWORKS_API_KEY`; no gasto de créditos |

Regenerar JSON: `platform/venv/bin/python3 platform/scripts/ops_78b2bac33edd_fleet_inventory.py`

## Reconciliación ops_cee6f8dd8599

El commit `000e150c` (≈166 archivos en `platform/scripts/`) era **solo CRLF→LF** (falso positivo de verificación).  
**No fusionado.** En este worktree: `git diff --ignore-cr-at-eol platform/scripts` vacío tras `git restore`.

## URLs privadas

| Acceso | URL | Auth |
|--------|-----|------|
| OpenCode UI (solo Intel) | `http://127.0.0.1:8787` | Loopback |
| OpenCode UI (LAN owner) | `http://192.168.1.4:8788` | `Authorization: Bearer $INNEROS_OPENCODE_OWNER_TOKEN` o header `X-InnerOS-Owner-Token` (proxy activo; usar navegador en LAN) |
| Browser humano (AG-55) | `http://192.168.1.4:8101/browser/session/...` | Token en URL (no persiste credenciales) |

Secretos en `~/data/ralfia/secrets/inneros-opencode.env` (plantilla creada por install script), **no** en prompts.

## Instalación aislada (Intel)

```bash
chmod +x platform/scripts/inneros_opencode_install_intel.sh
platform/scripts/inneros_opencode_install_intel.sh
```

Copia `platform/deploy/opencode/inneros-opencode.template.jsonc` → `~/.config/opencode/opencode.json`, fija puerto **8787**, habilita units `inneros-opencode-intel` y `inneros-opencode-owner-proxy`.

Completar en vault/env:

- `INNEROS_MCP_ROUTER_KEY` — misma clave que `MCP_API_KEY` para perfil router
- `INNEROS_OPENCODE_OWNER_TOKEN` — bearer LAN (rotar desde vault owner)

## Sesión por OPS/task_id

```bash
export PYTHONPATH=platform
platform/venv/bin/python3 platform/scripts/ops_opencode_session_bootstrap.py \
  --task-id ops_78b2bac33edd --json
```

Devuelve worktree aislado (`local_execution_plane.create_worktree`), `opencode --session ops_<task_id>`, checkpoints vía snapshots OpenCode.

## Validación y evidencia

```bash
export PYTHONPATH=platform
export MCP_API_KEY=...   # desde vault
platform/venv/bin/python3 platform/scripts/ops_78b2bac33edd_validate_stack.py
```

Salida: `platform/var/evidence/ops_78b2bac33edd_stack_validation.json`

Incluye:

1. **Tool call real** en vLLM (`get_weather` / ciudad)
2. **25 tools** `chatgpt_compact` vía MCP
3. **Screenshot** sandbox `http://127.0.0.1:8771` (perfil `ops_78b2bac33edd`)
4. **OpenCode UI** HTTP
5. (Opcional) `OPENCODE_VALIDATE_WORKTREE=...` + `opencode run` iterativo Qwen

## Playwright / MFA / formularios reales

- Perfiles aislados: `BROWSER_OPS_USER_DATA` / `profile=` en AG-55.
- **dry_run** por defecto; `confirm_submit` requerido para envíos sensibles (política existente AG-55).
- MFA/CAPTCHA: `browser_session_start` + broker humano (`platform/inneros_core_runtime/browser_session_broker.py`).

## Nexus (perfil alternativo)

FlashOps expone lane `nexus_auto` solo si `FIREWORKS_API_KEY` está materializada. Perfil documentado en `flashops/service/lanes.py`; **no configurado** en esta tarea para evitar créditos externos.

## Bloqueos conocidos

- **SSO InnerOS ↔ OpenCode:** pendiente integración OAuth corporativa; mitigación actual = proxy bearer LAN + loopback.
- **OpenCode MCP remote schema:** validar `type: remote` en versión instalada; fallback CLI `opencode mcp add inneros_router --url http://127.0.0.1:8250/router/mcp --header X-API-Key=...`
- **code-server / k8s cluster:** no presentes en Intel; no instalados (fuera de alcance urgente).

## Commits en worktree

Ver `git log` rama `cursor/ops-78b2bac33edd` — documentación, scripts, units, evidencia. Sin cambios masivos en `platform/scripts/`.