# InnerOS — handoff próximo chat (2026-12-16)

**Owner:** Rafael (hrlg)  
**IMPORTANTE:** Este archivo tiene TRES capas. Si te piden “qué pendiente hay”, responde PRIMERO solo la **capa A**. No sustituyas con backlog histórico de Stripe/Contifico/PR viejos a menos que el owner lo pida.

**Regla:** evidencia viva (Mongo/Temporal/luces/commit) > ACK, claim, PID u `ok: true` de API.

---

## CAPA A — Trabajo ACTIVO de ESTE chat (2026-12-16) ← LEER PRIMERO

Esto es lo que estábamos desarrollando / depurando en el chat de Continuidad (Cursor Auto), no el backlog general.

### Problema vivo
1. Rafael mandó **2 tareas de prueba a Antigravity**, las **aprobó en el celular con ntfy**, y **no se ejecutaron solas**.
2. Luego el sistema reportó avance por **ACK de API DMX**, pero **las luces de la casa NO se encendieron** → objetivo físico fallido.
3. Conclusión del chat: **ntfy→claim→ejecución NO es de confianza aún**; **API ok ≠ luces**.

### OPS a reutilizar (NO duplicar)
| task_id | título | estado | verdad owner |
|---------|--------|--------|--------------|
| `ops_a66b127e006a` | DMX · Locura Total · Intel | `verification` / no DONE físico | luces no confirmadas |
| `ops_c9dee06652c0` | DMX · Amor y Paz · AMD | `verification` / no DONE físico | luces no confirmadas |

### Parches hechos en este chat (runtime Intel vía SCP; no asumir merge en main)
- `platform/inneros_core_runtime/ops_auto_claim_admission.py` — no aparcar forever por `worktree_create_failed` recuperable
- `platform/inneros_core_runtime/interactive_provider_bounded_executor.py` — ruta device DMX AG-59 (no coding/pytest)
- `platform/inneros_core_runtime/agents/ag59_dmx_artnet_orchestrator.py` — alias Locura Total / Amor y Paz
- Tests: `platform/tests/test_ide_handoff_tasks_do_not_loop.py`

### Siguiente pasos CAPA A (orden)
1. Confirmar con Rafael si vio luces (`chill_lounge` se dejó running en motor; Art-Net `192.168.1.10`).
2. Si NO vio luces → depurar camino físico Art-Net/fixtures (no más “completed” de papel).
3. Si SÍ vio luces → cerrar circuito **ntfy → claim → escena sola** con prueba nueva y evidencia.
4. Commit/push de los 3 parches solo si el owner lo pide.
5. Criterio: no declarar el sistema “confiable para otras tareas” hasta que exista una prueba ntfy→efecto real.

### Motor DMX (contexto técnico de este chat)
- Unidad: `inneros-dmx-engine.service` en Intel
- API: `127.0.0.1:18796`
- Nodo: `DMX_NODE_IP=192.168.1.10`
- ACK `ok/running` sin confirmación visual del owner = **no DONE**

---

## CAPA B — Esperando Rafael (bloquea otros carriles; NO es el foco DMX)

- Stripe `rk_test_` (si falta para commerce completo)
- Vultr allowlist IP `191.99.40.29`
- `CONTIFICO_API_KEY` (AG-17 escritura)
- Inventario físico Contifico (stock = 0 en fuentes)

Solo mencionar si preguntan “qué necesitas de mí” o commerce/Contifico.

---

## CAPA C — Backlog histórico / hardening (NO confundir con CAPA A)

Cola de sesión larga; **no** era el foco del cierre de este chat:

- Daily Life Memory → Notion (`8a1a5f80-…`) + clasificación epistémica
- Documentos comerciales: numbering/logos/fotos
- PST ingest idle backoff
- Memory curator modelo 7b
- Studio Capability Router (~7 caps missing)
- MCP claim/complete en Capability Router
- Owner Vault caps en router + secreto Jorge
- Dedupe `coordination_owner_summary`
- Release attestation / LKG UNSET
- Dev Swarm objetivos grandes
- Uncommitted local ag55/ag56/ag59/catalog (no mergear a ciegas)

Hecho relevante (no rehacer): flota ~32/33, fanout helpers, Ollama AMD, vault backup, paid_api_guard, sync deploy/, vLLM concurrency, loops PR #390, Contifico audit stock 0, Mongo backup AMD, kit provision.

---

## Vultr — estado y pendiente (no asumir terminado)

- **MCP HA tercer anillo Vultr: NO terminado** (gateway `inneros_compact_vultr` pendiente; ver `platform/docs/MCP_HA_INTEL_AMD.md`, `platform/docs/VULTR_BACKUP_NETWORK.md`).
- **API Vultr desde homelab:** diagnóstico previo 401 `Unauthorized IP address`; existe transporte SSH al VM estático `45.32.171.62` documentado en `docs/VULTR_STABLE_API_EGRESS.md` (`~/.config/inneros/vultr-api-transport.json`). Verificar si el owner aún quiere allowlist IP `191.99.40.29` o si ya va por transporte SSH.
- **Backup atlas** `45.32.171.62` tenía SSH timeout desde homelab; fallback local Mongo slice.
- **Commerce en Vultr:** `deploy/commerce-api` + DNS `commerce.innerchispa.us` + TLS/webhook Stripe = carril **Codex** (ver `docs/INNEROS_CODEX_COMMERCE_HANDOFF_20261216.md`), no pisar desde Cursor.
- Créditos promocionales Vultr Inference caducan; no crear VMs sin plan/aprobación.

## Arranque del chat nuevo

1. Leer **CAPA A** completa.
2. MCP InnerOS si hay: resume `ops_a66b…` / `ops_c9dee…` o bootstrap `agent_id=cursor`.
3. `get_coordination_live` + Mongo de esas dos ops.
4. Responder pendientes = **solo CAPA A**, salvo que Rafael pida B o C.
5. No inventar que “ya está arreglado el ntfy→luces”.

## Modelo

Auto = router Cursor. El LLM concreto lo elige Rafael en el selector del chat.
