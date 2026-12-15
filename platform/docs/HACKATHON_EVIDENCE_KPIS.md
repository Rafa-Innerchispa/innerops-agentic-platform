# InnerOS — Dossier de evidencia y KPIs (hackathon, 2026-12-15)

**Regla de honestidad:** cada número aquí es **medido** en los nodos reales
(AMD Radeon AI PRO R9700 34.2 GB / Intel RTX 3060 12 GB) durante la sesión del
15 de diciembre de 2026. Lo estimado o inferido se etiqueta como tal.
Nada de este documento se basa en CI, ACK ni commits: es observación directa
de runtime, sysfs, contadores de contenedores y bases de datos.

Clasificación heredada del baseline KPI (`docs/KPI_ROI_EVIDENCE_2026-08-29.md`):
`measured` (medido directo), `estimated`, `inferred`, `manual`.

---

## 1. Rendimiento de inferencia local (AMD, vLLM Qwen3-Coder-30B-AWQ)

| Métrica | Antes | Después | Ganancia | Clase |
|---------|-------|---------|----------|-------|
| Concurrencia real (KV cache / max-num-seqs) | 1.00x | **3.99x** | **+299%** | measured |
| Throughput agregado (1 req → 8 req) | 53.8 tok/s | **133.7 tok/s** | **2.49x** | measured |
| Techo de salida por respuesta | 3,200 tokens | **8,192 tokens** | **+156%** | measured |
| Contexto máximo (`--max-model-len`) | limitado | **32,768** | — | measured |
| Arranque `idle → chat` (carga 16 GB pesos + grafos) | — | **389.8 s** | — | measured |
| Liberación `chat → idle` | — | **~5 s** | — | measured |
| VRAM libre en `idle` | — | **34.14 GB / 34.2 GB** | — | measured |

**Cómo se obtuvo:** el 15-12 se detectó que vLLM corría con concurrencia 1x
(`--max-num-seqs` bajo y sin prefix caching) pese a tener 34 GB de VRAM. Se
versionó la config (`docker-compose.vllm.yml`) y se relanzó con
`--max-num-seqs 8 --enable-prefix-caching --max-model-len 32768`; las cifras
salen de `vLLM logs` (KV cache size / maximum concurrency) y pruebas de carga
reales con 1 y 8 peticiones concurrentes.

---

## 2. Relevo Intel (Ollama `qwen2.5-coder:7b`, RTX 3060 12 GB)

| Métrica | Antes (frío) | Después (caliente) | Ganancia | Clase |
|---------|--------------|--------------------|----------|-------|
| Primera respuesta tras arranque | **109 s** | **0.30–0.41 s** | **~300x** | measured |
| Velocidad de generación | — | **~102 tok/s** | — | measured |
| Uso de GPU | — | **100% GPU** | — | measured |
| Estado de ruteo | — | `relief-state.json` → `usar_intel_relevo` cuando AMD no está en chat | — | measured |

**Cómo se obtuvo:** la primera generación del 7B en frío tardaba ~109 s por
inicialización CUDA/captura de buffers. Se añadió `warm_local_models.py`
(oneshot al boot con `keep_alive=24h`) y `inference_relief_daemon.py` (sondeo
cada 15 s del modo GPU del AMD). El tiempo caliente es el medido en la prueba
de relieve mientras el AMD estaba en modo video/idle.

---

## 3. Higiene de disco y recursos

| Métrica | Valor | Clase |
|---------|-------|-------|
| ROCm del host purgado en AMD | **~22 GB liberados** | measured |
| Disco AMD tras limpieza | 234 GB / 53% usado · **213 GB libres** | measured |
| Disco AMD tras fallo de pull + recuperación (15-12 19:00 UTC) | 341 GB / 77% usado · **106 GB libres** | measured |
| Imágenes ROCm en AMD | `vllm 10.1` (107 GB), `vllm 10.2` (66.7 GB), `pytorch 10.2` (39.1 GB) | measured |
| Modelos de video en disco | Wan2.1 T2V 1.3B + UMT5 + VAE = **9.2 GB** | measured |
| Residuos systemd vLLM | **697 reinicios** detenidos (unidad fantasma) | measured |

**Nota operativa (incidente 15-12 ~18:44–19:05 UTC):** el primer intento de
`pin video` falló porque el contenedor de video moría a los ~4 s
(`python: command not found`; la imagen ROCm solo trae `python3` y no trae
`git`/`ffmpeg`). El rollback intentó bajar la imagen vLLM 10.2, el pull murió
por timeout de red y la GPU quedó en `idle`. Se corrigió el compose de video
(instala `git`/`ffmpeg`, clona a `/tmp` y copia, usa `python3`) y se fijó el
default de vLLM a la imagen 10.1 local ya validada; se restauró el servicio
chat. **La 10.2 de vLLM dio OOM** cargando pesos en 34.2 GB y queda documentada
como no validada hasta ajustar VRAM.

**Video T2V de punta a punta — VALIDADO (15-12 ~19:11 UTC):**

| Métrica | Valor | Clase |
|---------|-------|-------|
| Turno `pin video` (chat → video) | **181.3 s** (incluye bajar vLLM, liberar VRAM 31.6 GB, arrancar ComfyUI) | measured |
| ComfyUI listo (`/system_stats` 200, `/object_info` 200) | sí | measured |
| Workflow Wan2.1 T2V 1.3B (33 frames, 480×832, 4 steps) | **45.62 s** (`Prompt executed in 45.62 seconds`) | measured |
| Archivo generado | `inneros_smoke_00001_.mp4` · **314,129 bytes** (>0) | measured |
| Relevo Intel durante modo video | `relief_active=true`, `routing_hint=usar_intel_relevo`; Ollama `qwen2.5-coder:7b` respondió `RELIEF_OK` en GPU | measured |

---

## 4. Backups y recuperación (DR)

| Métrica | Valor | Clase |
|---------|-------|-------|
| Backup Mongo AMD | `mongo_pcdoctor_swarm_20261215T180220Z.archive.gz` · **1.3 GB** | measured |
| Colecciones en BD viva (`pcdoctor_swarm`) | **355** (intacta durante todo el drill) | measured |
| Tareas en BD viva (`ralfia_ops_tasks`) | **7,604** | measured |
| Restauración aislada (drill) | `pcdoctor_swarm_drill_20261215T182216Z`: **136 colecciones**, **1,906,715 documentos** restaurados, 0 fallos | measured |
| Bases drill eliminadas tras verificar | 3 (`...20261129T033918Z`, `...20261129T034439Z`, `...20261215T182216Z`) → **0 restantes** | measured |
| Tamaño de BD viva tras drill | 355 colecciones sin cambios | measured |

**Incidente durante el drill:** Mongo en Intel reinició una vez
(`restarts=1`, `oom=false`, `exit=0`) justo al final del restore; el drill
quedó restaurado con 1,906,715 documentos y 0 fallos antes del cierre, y la BD
viva quedó intacta. Se documenta como observación, no como fallo del drill.

---

## 5. Flota de agentes y coordinación

| Métrica | Antes | Después | Clase |
|---------|-------|---------|-------|
| Agentes vivos de la flota | 19 / 33 | **32 / 33** | measured |
| Fan-out real (4 tareas concurrentes, 30B) | — | **3 / 4 completed con commit**, todas en 30B | measured |
| Defectos de coordinación corregidos | — | **7 capas contradictorias** + bucle de reclamo infinito en 4 tareas | measured |
| Líneas de desarrollo varado recuperadas | — | **2,389 líneas** (PR #374 fusionado) | measured |
| Agente GitLab en Owner Vault | 401 | **0 errores 401, PAT válido** | measured |
| Contífico `CONTIFICO_API_KEY` | ausente | resuelto por Owner Vault (no en texto plano) | measured |
| Stock real Contífico (dos fuentes) | — | **0 unidades** (no se puede facturar stock inexistente) | measured |

---

## 6. Navegador local (AG-55 Playwright) — alternativa sin créditos Codex

| Prueba | Resultado | Clase |
|--------|-----------|-------|
| `agent_browser_run_task("screenshot", "https://github.com", dry_run=False)` en Intel | **ok=true, 5.7 s**, PNG guardado en `evidence/` | measured |
| Dominio no listado (`https://example.com`) | **bloqueado** (`domain_or_ip_not_allowlisted`) | measured |
| IP privada fuera de Bellini (`192.168.1.1`, `10.0.0.1`) | **bloqueada** (`private_network_forbidden`) | measured |
| Evidencia acumulada en disco | **695 capturas** en `/home/rlopez/data/ralfia/browser_ops/evidence/` | measured |
| Broker de sesión humana (`POST :8101/browser/api/session/start`) | **ok=true**, URL LAN con token efímero y TTL 300 s | measured |
| Perfil MCP `browser_ops` | 9 herramientas dedicadas | measured |

---

## 7. Commerce / Stripe (sandbox)

| Prueba | Resultado | Clase |
|--------|-----------|-------|
| Secret key restringida en Owner Vault (`category: stripe`) | `rk_test_...` presente, **107 caracteres** (descifrada en proceso, no impresa) | measured |
| Resolución desde venv de commerce (`pymongo 4.20.3`, `cryptography 51.0.1`, `stripe 17.1.0`) | `vault_ok=True` | measured |
| `OwnerVaultCredentialBroker` unit tests | **4/4 passed** (`test_stripe_owner_vault_broker.py`) | measured |
| `live` sin webhook secret | devuelve `None` (fail-closed) | measured |
| `test` sin webhook secret | acepta `rk_test_...`, webhook responde `invalid_webhook` | measured |
| Commerce `readyz` en AMD | `ok=true`, `role=backup_readonly`, `write_enabled=false`, **238 SKUs** | measured |
| Protección single-writer | mutaciones en AMD devuelven **503** | measured |

---

## 8. Guard de gasto en APIs pagas por uso

| Capacidad | Estado | Clase |
|-----------|--------|-------|
| Presupuesto diario/mensual por proveedor (fail-closed) | activo (`paid_api_guard.py`) | measured |
| Kill switch global | `INNEROS_PAID_API_GLOBAL_KILL_SWITCH=1` bloquea todo al instante | measured |
| Ledger auditable | Mongo `paid_api_budget_ledger` | measured |
| Proveedores cubiertos | OpenAI, Anthropic, Nebius, DeepSeek, Fireworks, AIMLAPI, OpenRouter, AssemblyAI, BrightData | measured |

---

## 9. Producto replicable (appliance)

| Entregable | Ruta | Estado |
|------------|------|--------|
| Guía de réplica desde cero | `platform/deploy/INNEROS_APPLIANCE_REPLICATION.md` | creado |
| Bootstrap idempotente por rol (`amd` / `intel`) | `platform/deploy/bootstrap_appliance_node.sh` | creado |
| Plantilla `.env` sin secretos (11 secciones) | `platform/deploy/env/appliance.template.env` | creado |
| Compose vLLM (default imagen validada) | `platform/deploy/amd/docker-compose.vllm.yml` | corregido |
| Compose ComfyUI (instala git/ffmpeg, python3, clone a /tmp) | `platform/deploy/amd/docker-compose.video.yml` | corregido |
| Smoke test T2V de punta a punta | `platform/scripts/video_t2v_smoke.py` | creado |

---

## 10. Qué falta / límites honestos

- **Prueba de video ComfyUI de punta a punta**: **completada y validada**
  (`inneros_smoke_00001_.mp4`, 314,129 bytes, 45.62 s). El turno `pin video`
  tarda ~3 min y el relevo Intel responde durante ese turno.
- **vLLM ROCm 10.2**: imagen descargada pero no validada (OOM en 34.2 GB con
  los parámetros actuales). El default queda en 10.1 validada.
- **Stripe webhook signing secret**: pendiente; el flujo `test` funciona para
  crear sesiones de checkout, pero la confirmación por webhook falla cerrada
  hasta cargar `nexus_commerce_test_webhook_secret`.
- **Catálogo de producción**: los 238 SKUs tienen `checkout_test_enabled=false`
  por defecto (default-deny); habilitar por aprobación versionada antes de
  cobrar en producción.
- **Inventario físico**: stock Contífico en 0; no facturar hasta cargar stock real.

---

## 11. Cómo reproducir la medición

```bash
# Inferencia AMD
curl -s http://127.0.0.1:8000/v1/models
docker logs inneros-vllm-qwen3-coder-30b-awq 2>&1 | grep -iE "KV cache|maximum concurrency"

# Estado GPU / turno
/home/rlopez/inneros/inneros_core/platform/venv/bin/python3 \
  /home/rlopez/inneros/inneros_core/platform/deploy/amd/gpu_switch.py status

# Relevo Intel
cat /home/rlopez/data/ralfia/relief-state.json
curl -s http://127.0.0.1:11434/api/tags

# Navegador local
/home/rlopez/inneros/inneros_core/platform/venv/bin/python3 -c \
  "from raphiia_openai.agents import ag55_browser_ops_agent as a; print(a.agent_browser_status())"

# Commerce / Stripe (sin imprimir secretos)
curl -s http://127.0.0.1:8168/api/commerce/readyz
cd platform && python -m pytest tests/test_stripe_owner_vault_broker.py -q
```
