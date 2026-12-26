# Cómo pedir una tarea en lenguaje natural (para ChatGPT o Cursor)

Hablas normal. **ChatGPT traduce** a `create_ops_task` + autorización + claim. Tú no memorizas `ops_…`.

## Lo mínimo que debes decir (una sola vez por tarea)

Incluye **quién**, **qué** y **que autorizas**. El **repo de GitHub** solo hace falta cuando la tarea es **cambiar código** en un proyecto.

1. **Quién ejecuta:** Antigravity, Cursor o Codex (o InnerOS para casa/dispositivos).
2. **Qué quieres** (objetivo concreto).
3. **Repo** — solo si vas a tocar código: puedes decir el proyecto (“GhostBridge”, “innerops”) sin el nombre completo; InnerOS intenta resolverlo al crear la tarea.
4. **Que autorizas** que trabaje (gasto de agente si aplica).

### Complejidad / modelo (opcional, sin memorizar nombres)

Puedes decir **`model_tier economy`** (barato, por defecto), **`standard`**, **`frontier`** (trabajo difícil), o **`local`** (sin créditos nube). ChatGPT lo pasa en el payload; InnerOS elige el modelo del proveedor. Si no dices nada, va **economy**.

> Autorizo a Codex en `Rafa-Innerchispa/innerops-agentic-platform`, **tier economy**: arreglar el test X.  
> Autorizo a Codex, **tier frontier**: diseño de arquitectura multi-nodo con evidencia.

Ver también `OPS_INTERNAL_MODEL_ECONOMY.md`.

### Nodo Intel vs AMD (Antigravity / Codex)

Si no dices nada, **Antigravity va a Intel** (`.4`). Puedes forzar en la misma frase:

- *“… en **AMD**”* / *“Antigravity **en la .5**”*
- *“… en **Intel**”* / *“en la .4”*
- *“**auto**”* o *“balancear”* → elige el nodo con más capacidad libre

También vale el parámetro MCP `execution_node=intel|amd|auto`. Al aprobar, solo el nodo elegido puede **claim**; el otro queda en espera de peer (`execution_host_routing`).

### Sin repo (casa, luces, Home Assistant, prueba en runtime)

> Autorizo a Antigravity: **enciende la luz de prueba** en AMD. Sin GitHub.

InnerOS clasifica esto como **operacional** (`repo_optional`, sin worktree).

### Plantilla (copiar mentalmente)

> **Autorizo a [Antigravity|Cursor|Codex]** en el repo **`Owner/nombre`**: [qué quieres que haga]. No dupliques tareas viejas; usa la OPS existente si ya hay una.

### Ejemplo real

> Autorizo a Antigravity en `Rafa-Innerchispa/ghostbridge-kiroween-2026`: implementar aprobación owner para encender una luz de prueba en AMD, con tests. No crees otra OPS si ya existe la de GhostBridge.

## Qué haces tú después (solo una vez por tarea)

1. Llega **ntfy / InnerOS Owner** → **Aprobar** (no uses enlaces viejos para cancelar).
2. Espera notificación de **completada / bloqueada / fallida** (WhatsApp o chat).

Si no apruebas, la tarea **no ejecuta** — no es un fallo de coordinación.

## Qué NO hace falta que digas

- No digas `ops_abc123` (salvo seguimiento).
- No digas `create_ops_task` ni nombres de herramientas MCP.
- No repitas la orden en tres chats (provoca duplicados).

## Si “no pasa nada”

ChatGPT debe comprobar `list_ops_tasks` con el título o correlación, no crear otra. Si la tarea lleva horas en `in_progress`, el lifecycle reconciler en el servidor la repara; si falta repo en el objective, vuelve a pedir con el **nombre del repo explícito**.

Ver matriz técnica: `OPS_TASK_FAILURE_REMEDIATION.md`.