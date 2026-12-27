# Orden universal — primer mensaje de cualquier chat nuevo

**Versión:** 2026-12-27 · Universal Memory + cuatro carriles.

Pégalo **una vez** al abrir Cursor, Codex, Antigravity o ChatGPT (MCP Small). Después el agente no depende del historial del chat.

## Texto único (copiar)

```text
InnerOS — arranque universal
1) MCP Small: get_coordination_live() y lee universal_memory.
2) Si hay ops_<id>: inneros_resume_ops_task(task_id=..., agent_id=<cursor|codex|antigravity|chatgpt>).
   Si no: agent_context_bootstrap(agent_id=..., task_id o project_id si lo tengo).
3) Detalle memoria: capability inneros.universal_memory.snapshot.v1 (solo lectura).
4) Trabajo: misma ops_ y worktree; checkpoint al cerrar cada fase (agent_context_checkpoint).
5) Revisión: cualquier agente puede leer snapshot; reasignar ejecutor solo con lease/handoff autorizado.
6) Carril A/B/C/D según INNEROS_CARRILES; no deploy/merge/gasto cloud sin permiso explícito.
7) Cierre honesto: evidencia + SHA; completed ≠ producto sin certificación Dot.
Autorizo esta sesión para reintentos dentro del mismo ops_ y alcance (sin nuevas ops duplicadas).
```

## Qué cambia “por dentro” vs lo que ves tú

| Tú (Owner) | Sistema |
|------------|---------|
| Misma PWA / owner-ops / Notion | Igual |
| Una autorización por sesión o por ops (tarjeta 2 en OWNER_PROMPTS) | `owner_authorized_at` + canales verificados |
| Escuchas Alexa en claimed / ejecutando / terminada | Cola Mongo + `inneros-alexa-announce-queue` (canarios sintéticos **no** hablan) |
| No pegas chats largos | Bootstrap + Universal Memory |

## Automático después del arranque

1. Agente lee **ops activas**, lease y último **checkpoint**.
2. Ejecuta checklist (local-first).
3. Escribe **checkpoint** → dispara lifecycle (ntfy + Alexa si activo).
4. Otro agente puede **continuar la misma ops_** (tarjeta 4 OWNER_PROMPTS) leyendo snapshot, no el chat anterior.
5. **Revisor** (Codex/Dot) = lectura + verificación; si no hay revisor, autofinish solo con evidencia sintética/canary o policy de la ops.

## Docs

- Memoria: [INNEROS_UNIVERSAL_MEMORY.md](INNEROS_UNIVERSAL_MEMORY.md)
- Prompts cortos: [INNEROS_OWNER_PROMPTS.md](INNEROS_OWNER_PROMPTS.md)
- Bootstrap MCP: `platform/docs/AGENT_CONTEXT_BOOTSTRAP_V1.md`