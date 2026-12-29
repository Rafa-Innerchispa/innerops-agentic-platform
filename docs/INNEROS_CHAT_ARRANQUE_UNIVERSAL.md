# Orden universal — primer mensaje de cualquier chat nuevo

**Versión:** 2026-12-27 · Universal Memory + cuatro carriles.

## No hay magia en el chat — esto es lo “para siempre”

Los LLM **no guardan** tu prompt entre chats. Lo persistente es **otra capa**:

| Dónde queda grabado | Qué hace | ¿Tú pegas cada vez? |
|--------------------|----------|---------------------|
| **Cursor** | Regla `.cursor/rules/inneros-context-bootstrap.mdc` (alwaysApply) | **No** — Cursor arranca solo con MCP |
| **Codex / Antigravity** | `docs/CODEX_INNEROS_BOOTSTRAP.md`, `AGENTS.md` en el repo | Solo si el IDE no lee reglas del repo |
| **ChatGPT** | Instrucciones del GPT / proyecto + MCP Small + Notion START HERE | Una vez en configuración del GPT |
| **Todas las ops nuevas** | `create_ops_task` inyecta `agent_context_markdown` (bootstrap compacto) | No |
| **Continuidad real** | Mongo `ops_*` + `agent_context_checkpoint` + Universal Memory | No — ahí vive el trabajo |

**Resumen:** pegas el bloque de abajo **solo** la primera vez que configuras un agente o si abres un chat **sin** MCP/reglas. En Cursor con InnerOS conectado, abre chat → di “retoma `ops_…`” y basta.

---

## Texto único (configuración o chat sin reglas)

```text
InnerOS — arranque universal
1) MCP Small: get_coordination_live() y lee universal_memory.
2) Si hay ops_<id>: inneros_resume_ops_task(task_id=..., agent_id=<cursor|codex|antigravity|chatgpt|meta>).
   Si no: agent_context_bootstrap(agent_id=..., task_id o project_id si lo tengo).
3) Detalle memoria: capability inneros.universal_memory.snapshot.v1 (solo lectura).
4) Trabajo: misma ops_ y worktree; checkpoint al cerrar cada fase (agent_context_checkpoint).
5) Cambio de agente: capability ops.executor.handoff.v1 (token actual) o tarjeta 4 OWNER_PROMPTS.
6) Carril A/B/C/D según INNEROS_CARRILES; no deploy/merge/gasto cloud sin permiso explícito.
7) Cierre honesto: evidencia + SHA; completed ≠ producto sin certificación Dot.
Autorizo esta sesión para reintentos dentro del mismo ops_ y alcance (sin nuevas ops duplicadas).
```

---

## Flujo normal (automático)

1. Abres **chat nuevo** en Cursor (regla + MCP).
2. `get_coordination_live()` / resume ops.
3. Trabajo → **checkpoint** → lifecycle (ntfy + Alexa si activo; canarios sintéticos mudos).
4. Otro agente: **handoff** con `ops.executor.handoff.v1` o claim tras handoff — misma `ops_*`, token viejo no sirve para `complete`.

---

## Enlaces

- Memoria: [INNEROS_UNIVERSAL_MEMORY.md](INNEROS_UNIVERSAL_MEMORY.md)
- Prompts cortos: [INNEROS_OWNER_PROMPTS.md](INNEROS_OWNER_PROMPTS.md)
- Bootstrap MCP: `platform/docs/AGENT_CONTEXT_BOOTSTRAP_V1.md`