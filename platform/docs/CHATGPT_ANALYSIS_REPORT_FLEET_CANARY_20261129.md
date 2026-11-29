# Informe para análisis (ChatGPT) — Fleet canary, coordinación y cierre de tareas

**Audiencia:** ChatGPT móvil / coordinador InnerOS  
**Generado:** 2026-11-29 (UTC) — ~28 nov 2026 23:50 **America/Guayaquil**  
**Autor del run:** Cursor Cloud Agent (sesión fleet-canary)  
**Repo / PR:** `innerops-agentic-platform` — PR **#304** (`cursor/fleet-canary-matrix-a8d4`)

---

## 1. Resumen ejecutivo (lectura obligatoria)

| Afirmación del owner | ¿Es cierta hoy? | Evidencia |
|----------------------|-----------------|-----------|
| “Los modelos locales ya corren solos y terminan tareas OPS” | **Parcial** | AMD vLLM responde; **Intel Ollama no** (puerto 11434 caído al momento del informe). Los “local probes” son **curl de salud**, no inferencia ni dispatch Dev Swarm. |
| “Antigravity desde ChatGPT: crea → ejecuta → termina → reviso todo” | **Parcial / no certificado en flujo real** | Se probó **canario sintético bounded** (sin gasto Gemini). El flujo **real** desde ChatGPT sigue pidiendo **autorización owner** y ejecución acorde al binding (claim/headless o IDE). |
| “La coordinación está completa” | **Parcial** | Matriz 6/6 synthetic OK; cola **0 blocked**, **0 FLEET colgados**. Temporal/WhatsApp/Mongo alineados en canarios. **No** es certificación de deploy productivo en `main` desplegado. |
| “Al terminar, quien pidió no relee toda la información” | **Mejorado, no 100% resuelto** | Ver §5. Handoff a ChatGPT era un **stub** de una línea; hay fan-out `OPS_COORDINATION` y `list_ops_tasks(task_id=…)` con documento completo. **MCP Small** en `raphiia_openai` no exponía `task_id` en `list_ops_tasks` — corregido en este PR + cuerpo de handoff ampliado. |

**Conclusión honesta:** Lo ejecutado fue una **batería de canarios de infraestructura** (Intel/AMD × proveedores externos **sin créditos**), no una demostración de que **cada** orden futura de ChatGPT con Antigravity corra modelo real y cierre con revisión rica en el chat sin que ChatGPT llame MCP.

---

## 2. Qué se hizo (alcance técnico)

### 2.1 Higiene de cola
- Script `ops_clear_blocked_queue.py` y `ops_queue_hygiene_zero_pending.py`.
- Estado vivo al cierre del informe: **blocked = 0**, **FLEET no terminal en vuelo = 0**.

### 2.2 Matriz fleet (`inneros_fleet_canary_matrix.py`)
- Nodos: **Intel** (`ralphi-ia-ver-10`) y **AMD** (`ralfiia-amd`, SSH 192.168.1.5).
- Proveedores: **antigravity**, **codex**, **cursor**.
- Modo: `SYNTHETIC_CANARY` — tocar solo markdown marker (`docs/*_CANARY.md`), unittest de receipt, **sin** `INNEROS_*_OPS_ALLOW_MODEL_EXEC`.
- Auth temporal: `owner_authorization_channel=synthetic_canary`, `INNEROS_OPS_SYNTHETIC_CANARY_AUTH=1`, `NOTIFY_OPS_*=0` **solo en el script** (no debe quedar en `.env` de prod).
- Fixes de carrera: suprimir **headless spawn on claim** para `from_agent=inneros_fleet_canary_matrix`; bypass **allowance de créditos** solo en canarios; marker **Cursor** en bounded executor.

### 2.3 Resultado matriz (evidencia)
- Archivo: `/home/rlopez/inneros/inneros_core/var/evidence/fleet_canary_matrix_20261129T043858Z.json`
- **6/6 OK** (Antigravity/Codex/Cursor × Intel/AMD), `all_ok: true`.
- Ejemplo tarea Antigravity AMD completada: `ops_94c993b97305`, correlación `FLEET-AMD-ANTIGRAVITY-20261129T043848Z-09C370`.

### 2.4 Modelos locales
| Nodo | Probe | Resultado |
|------|-------|-----------|
| AMD | `GET :8000/v1/models` | OK |
| Intel | `GET :11434/api/tags` | **FAIL** (servicio inactivo) |

Tareas probe: `FLEET-LOCAL-*` — cerradas manualmente a `completed` tras curl (evitan `pending_human_review` huérfano).

### 2.5 Runtime vs Git
- Cambios aplicados en **runtime vivo** ` /home/rlopez/inneros/inneros_core/platform` vía **rsync** (Intel + AMD).
- Código versionado en **PR #304**; hasta merge + fleet-sync habitual, **NOT_CERTIFIED** para “producción = HEAD GitHub”.

---

## 3. Qué **no** se hizo (evitar confusión)

1. **No** se desactivó autorización owner en producción global — solo bandera de entorno en scripts de canario.
2. **No** se ejecutó Antigravity con **modelo Gemini real** ni Codex CLI con tokens.
3. **No** se probó extremo a extremo: mensaje WhatsApp/ChatGPT owner → `create_ops_task` → owner approve real → Antigravity headless con modelo → PR merge.
4. **No** se levantó Ollama en Intel de forma durable (intento `systemctl start ollama` — unidad inactiva en el host probado).

---

## 4. Flujo esperado: ChatGPT pide tarea Antigravity (producción)

```mermaid
sequenceDiagram
    participant Owner as Rafael / ChatGPT
    participant MCP as MCP 8102
    participant Mongo as Mongo OPS
    participant Intel as Nodo Intel
    participant AG as Antigravity runner

    Owner->>MCP: create_ops_task(assignee=antigravity)
    MCP->>Mongo: status queued
    Owner->>MCP: owner authorize (WhatsApp / MCP)
    Mongo->>Mongo: owner_authorized_at
    Intel->>AG: claim + bounded/headless (binding)
    AG->>Mongo: evidence, verification/completed
    Mongo->>Owner: TASK_COMPLETION + OPS_COORDINATION fanout
    Owner->>MCP: list_ops_tasks(task_id=...)
    MCP->>Owner: documento completo + evidence
```

**Requisitos para que “termine y se pueda revisar”:**
- `owner_authorized_at` (salvo canario sintético explícito).
- Claim en nodo correcto (`execution_node` Intel para muchas tareas Antigravity).
- Evidencia con commit/diff/tests según `ops_completion_policy`.
- ChatGPT debe **invocar** `list_ops_tasks(task_id=…)` o leer fan-out en `agent_messages` — el ping inicial de handoff **no** sustituye el documento Mongo.

---

## 5. ¿Está solucionado que el solicitante no relee toda la tarea terminada?

### Antes
- `emit_chatgpt_completion_handoff` enviaba ~6 líneas y la frase genérica “Use list_ops_tasks…”.
- El fan-out `OPS_COORDINATION` (`ops_coordination_broadcast.format_ops_report`) ya incluía resumen JSON (~6k chars) pero el handoff durable a **chatgpt** era mínimo.
- **MCP Small** (`raphiia_openai/mcp_server.py`): `list_ops_tasks` solo filtraba por `assignee` y `status` — **sin `task_id`**, dificultando fetch preciso desde ChatGPT móvil si usa ese servidor.

### Cambios en PR #304 (esta sesión)
1. Handoff de completion incluye **excerpt** de `format_ops_report` + línea explícita `list_ops_tasks(task_id=<id>)`.
2. `raphiia_openai/mcp_server.list_ops_tasks` delega a `inneros_core_runtime.coordination_live.list_ops_tasks` con **task_id**, **correlation_id**, **human_task_id**.

### Lo que sigue dependiendo del usuario / ChatGPT
- ChatGPT debe **llamar MCP** tras el ping (no asumir que el subject del mensaje es la evidencia completa).
- `code_diff` grande puede seguir truncado en vistas de chat; el **autoritativo** es Mongo + worktree + commit SHA en `evidence`.
- Verificación Temporal: algunas tareas fleet quedaron `completed` con `synthetic_close` si Mongo tardaba en `verification` — revisar `gate_verification` en tareas reales (no canario).

**Veredicto:** **Mejorado** el camino de releer evidencia; **no** es “coordinación 100% completa” hasta probar un caso **real** ChatGPT → Antigravity con owner auth normal y revisión en sesión móvil.

---

## 6. Comandos de verificación para ChatGPT (copiar/pegar en sesión con MCP)

```text
list_ops_tasks(task_id="ops_94c993b97305")
list_ops_tasks(correlation_id="FLEET-AMD-ANTIGRAVITY-20261129T043848Z-09C370")
get_coordination_live()
```

Campos útiles en respuesta: `status`, `evidence.agent_result`, `evidence.gate_verification`, `commit_sha`, `worktree`, `current_execution_state`, `owner_list_line`.

---

## 7. Pendientes recomendados (prioridad)

1. **Merge PR #304** + fleet-sync Intel/AMD + reinicio MCP si aplica.
2. **Ollama Intel:** instalar/habilitar unidad systemd; repetir `inneros_fleet_canary_matrix.py --apply` (probes locales).
3. **E2E real:** una sola orden desde ChatGPT móvil → Antigravity, con autorización owner real, correlación fija, y checklist de lectura post-`completed`.
4. **Restaurar notify:** confirmar `.env` sin `NOTIFY_OPS_CREATE_AUTHORIZATION=0` permanente.
5. **MSP** `ops_d635d2904521` si aún se necesita (fue superseded en limpieza blocked).

---

## 8. Glosario rápido

- **Synthetic canary:** ejecución bounded sin modelo de pago; marca archivo + unittest.
- **Bounded executor:** `temporal_bounded_executor` + markers innocuous.
- **NOT_CERTIFIED:** HEAD Git / runtime producción no verificado con attestation de deploy.

---

## 9. Referencias de archivo

| Artefacto | Ruta |
|-----------|------|
| Evidencia matriz | `/home/rlopez/inneros/inneros_core/var/evidence/fleet_canary_matrix_20261129T043858Z.json` |
| Script matriz | `platform/scripts/inneros_fleet_canary_matrix.py` |
| Handoff lifecycle | `platform/inneros_core_runtime/ops_lifecycle.py` |
| Fan-out reporte | `platform/inneros_core_runtime/ops_coordination_broadcast.py` |
| Listado canónico tasks | `platform/inneros_core_runtime/coordination_live.py` (`list_ops_tasks`) |

---

*Fin del informe — usar como contexto único para análisis; no interpretar canarios sintéticos como garantía del flujo ChatGPT + Antigravity con modelo real.*