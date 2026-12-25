# Handoff — saturación Intel 1.4 / AMD 1.5 y balanceo RAM (2026-12-24)

**Para:** otro chat / agente que esté levantando hackathons, MCP, forge, o stacks demo.  
**Runtime desplegado (Intel/AMD):** SHA **`9e3a695b`** o posterior en `~/inneros/inneros_core/platform/.runtime_git_sha` tras `sync_platform_fleet_from_main.sh`.  
**No repetir:** levantar `fm__l10n-ec-eval` 24/7, reactivar quoteops sin misión, ni asumir que “MCP 700 tools” es lo que usa ChatGPT.

---

## 1. ComfyUI — ¿para qué sirve?

**ComfyUI** es el motor local de **generación de imágenes/video por difusión** (grafos de nodos, checkpoints tipo RealVisXL, etc.). En InnerOS lo usan:

| Uso | Dónde |
|-----|--------|
| **Pipeline de vídeo** (imágenes + montaje ffmpeg) | `platform/docs/VIDEO_PIPELINE.md` — tools MCP `video_pipeline_health`, `generate_video_content` |
| **Studio / Video IA** (Kokoro + ComfyUI en Intel 3060) | Studio shell `:8188`, ver `STUDIO_COMFYUI_URL` en código studio |
| **Turno GPU en AMD** | `platform/docs/INNEROS_GPU_SWITCH_V1.md` — ComfyUI en **1.5** cuando `gpu_switch.py switch video` (vLLM baja para liberar VRAM) |
| **Capability gateway** | `studio_generate_*` / polling jobs ComfyUI |

**En Intel 1.4 hoy:** proceso host `~/apps/comfyui-venv/bin/python main.py --listen 0.0.0.0 --port **8188**`, ~**5 GiB RAM** aunque no haya cola activa (modelos/caché en memoria).

**Política acordada (P2):** no es servicio cliente 24/7. Preferir ComfyUI en **AMD** en modo video; en Intel solo si hay generación editorial activa. Parar Intel cuando idle: `INNEROS_COMFYUI_ON_INTEL=0` o matar el proceso anterior.

---

## 2. MCP — aclaración “700 vs 25”

| Puerto | Unit systemd | Cliente típico |
|--------|----------------|----------------|
| 8102 | `ralfia-mcp.service` | Catálogo grande (admin/LAN) |
| **8112** | `ralfia-mcp-profile@chatgpt_compact` | **ChatGPT** (~25 tools publicadas) |
| 8113 | `ralfia-mcp-profile@ide_ops` | Cursor/Codex |
| 8110 | `ralfia-mcp-profile@quoteops` | Cotizaciones — **off por defecto** |

Detalle: `platform/docs/MCP_RUNTIME_FOOTPRINT.md`.

**Hallazgo:** cada perfil corre el **mismo** `run_mcp_runtime.py`; el recorte es en lista expuesta, no en imports. Un perfil compact puede crecer a ~2 GiB RSS → self-heal reinicia si > 1.2 GiB.

---

## 3. Hallazgos de saturación (evidencia 2026-12-24)

### Intel (`ralphi-ia-intel`, 192.168.1.4)

| Factor | Impacto |
|--------|---------|
| Swap 8/8 GiB lleno | Fleet sync y stacks pesados empeoran latencia |
| Mongo Docker `mongod` | ~4+ GiB RAM, CPU alto (réplica rs0, cache WT ~4 GiB) |
| ComfyUI host | ~5 GiB RSS desde 16-dic |
| Stack `fm__l10n-ec-eval__*` (Frappe eval) | ~2–3 GiB+, **Up ~45h** — levantado sin misión cliente |
| 4× MCP antes del ajuste | `chatgpt_compact` llegó ~1.9 GiB RSS |
| Curator Notion | ~2k HTTP **404/día** — export roto; debe quedar off hasta arreglar export |

### AMD (`ralphi-ia-amd`, 192.168.1.5)

| Factor | Impacto |
|--------|---------|
| `mongod` nativo | ~8.7 GiB RSS |
| vLLM Qwen3-30B | ~5.5 GiB + VRAM cuando chat |
| MCP | 2 procesos; `ide_ops`/`quoteops` suele estar inactive |

---

## 4. Acciones ya aplicadas (Intel)

- [x] `quoteops` MCP **disabled** (`ensure_mcp_footprint_tiers.sh`, default `INNEROS_MCP_QUOTEOPS_ENABLED=0`)
- [x] `docker compose stop` en `/home/rlopez/frappe/benches/l10n-ec-eval` (todos los `fm__l10n-ec-eval__*`)
- [x] `ralfia-hackathon-scan.timer` y `ralf-hackathon-autopilot.service` **disabled**
- [x] Fleet sync → código balanceo en runtime + rsync AMD
- [x] Reinicio previo de `chatgpt_compact` cuando RSS inflado (~2 GiB liberados)

**No aplicado sin OK owner:** parar ComfyUI Intel, bajar Mongo `wiredTigerCacheSizeGB`, parar Open WebUI duplicado en Docker.

---

## 5. Código y scripts (repo)

| Artefacto | Rol |
|-----------|-----|
| `platform/inneros_core_runtime/ops_node_load_balancer.py` | swap≥85% o load≥6 → defer fleet; restart MCP si RSS alto |
| `platform/scripts/ops_ecosystem_self_heal_tick.py` | Integra balancer |
| `platform/inneros_core_runtime/memory_curator.py` | Skip permanente en 404 Notion |
| `platform/scripts/ensure_mcp_footprint_tiers.sh` | P0 compact+IDE; quoteops opcional |
| `platform/scripts/ops_tier2_hackathon_stack_idle.sh` | `status` \| `stop` \| `timers-off` |
| `platform/scripts/sync_platform_fleet_from_main.sh` | Llama footprint tiers tras sync |
| `platform/docs/INTEL_AMD_SERVICE_TIERS.md` | P0/P1/P2 |
| `platform/docs/ECOSYSTEM_RESILIENCE_V1.md` | Self-heal + balanceo |

---

## 6. Checklist para el otro chat (correcciones)

1. **Antes de levantar hackathon/Frappe eval:** ¿misión P0/P1 activa? Si no → **no** `docker compose up` en `l10n-ec-eval`.
2. **Hackathon scan:** no re-enable `ralfia-hackathon-scan.timer` sin owner; el scan de email no requiere stack Frappe.
3. **`ensure_stack_running.sh` / swarm_os:** revisar que no auto-levanten API/UI hackathon en Intel bajo presión de swap.
4. **MCP:** no habilitar `quoteops@8110` salvo misión comercial; no asumir que apagar 8102 es seguro si voz/admin usan `inneros_core`.
5. **ComfyUI Intel:** coordinar con `gpu_switch` AMD; si solo chat agents, Intel ComfyUI puede quedar **off**.
6. **Curator Notion:** re-enable solo con export URL válido y código `memory_curator` 404-skip desplegado.
7. **Verificar post-cambio:** `free -h`, `uptime`, `ps aux | grep run_mcp_runtime`, `docker ps --filter name=fm__`.

Comandos en Intel:

```bash
bash ~/inneros/inneros_core/platform/scripts/ops_tier2_hackathon_stack_idle.sh status
INNEROS_MCP_QUOTEOPS_ENABLED=0 bash ~/inneros/inneros_core/platform/scripts/ensure_mcp_footprint_tiers.sh
cat ~/inneros/inneros_core/platform/.runtime_git_sha
```

---

## 7. Contexto de conversación (Cursor)

Transcript completo (investigación + GitLab forge + este balanceo):  
`agent-transcripts/03e812c2-c213-49cb-a4ac-153ecb8c471d/03e812c2-c213-49cb-a4ac-153ecb8c471d.jsonl`  
(en la máquina del owner / proyecto Cursor InnerOS).

Handoff de continuidad global (siempre leer al iniciar): `platform/docs/INNEROS_COORDINATION_CONTINUITY_20261012.md` + MCP `get_coordination_live()`.

---

## 8. Limpieza cola OPS (2026-12-25)

Rafael pidió barrido total. En Intel:

```bash
PYTHONPATH=. ./venv/bin/python3 scripts/ops_owner_sweep_pending_queue.py --apply --limit 5000
```

Resultado: **0** filas no terminales en Mongo; ruido `matrix40r` / canaries / control MCP pendiente **cancelado** (`owner_sweep_queue_clean_20261225`). Evidencia: `var/evidence/ops_owner_sweep_pending_queue.json` en Intel.

Reparación código: `cancel_ops_task` ya cancela `blocked`/`partial`; push duplicado a Alexa omitido si `owner_authorized_at` + `awaiting_*_claim`.

## 9. Pendiente sugerido

- Documentar en Notion (opcional): `python3 platform/scripts/push_gitlab_contributorops_notion.py` en **Intel** (Windows sin `NOTION_DOCS_DATABASE_ID`).
- Política ComfyUI Intel: unit systemd on-demand vs siempre-on.
- Revisar timers que otro desarrollo haya reactivado (`systemctl --user list-timers | grep -i hack`).