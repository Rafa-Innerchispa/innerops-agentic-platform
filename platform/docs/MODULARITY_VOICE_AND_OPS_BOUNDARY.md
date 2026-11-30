# Modularidad: InnerOS Platform vs Ambient Guardian (Alexa)

## Regla de repositorio

| Capa | Repositorio canónico | Qué vive ahí |
|------|----------------------|--------------|
| **OPS, MCP, capabilities, Mongo** | [innerops-agentic-platform](https://github.com/Rafa-Innerchispa/innerops-agentic-platform) | `create_ops_task`, capabilities Dot (`coordination.ops.create_task.v1`), ntfy/PWA owner push, Temporal, routing Intel/AMD |
| **Alexa / Echo / Atlas Control** | [inneros-ambient-guardian-amazon-2026](https://github.com/Rafa-Innerchispa/inneros-ambient-guardian-amazon-2026) | Skill gateway, PIN/Voice ID, `ops_voice_approval`, `ops_announcements`, HA→Echo, programación por voz |

No duplicar lógica de skill, VerifyPerson ni TTS en `platform/`.  
No duplicar admission OPS ni capability registry en Ambient Guardian.

## Contrato entre repos

1. **Una sola verdad OPS:** Mongo `ralfia_ops_tasks` + `atlas_ops_owner_decisions` (escrito desde platform; **leído** por Atlas hydrator).
2. **Dot / ChatGPT** crean órdenes solo vía:
   - MCP tool `create_ops_task`, o
   - capability `coordination.ops.create_task.v1` (callable registry Dot).
3. **Alexa** autoriza vía Atlas (`ops_voice_approval` → `ops_whatsapp_owner` / broker); no crea tareas de producción sin pasar por el mismo ejecutor.
4. **Voz por fase** (iniciada, error, completada): implementar en Ambient Guardian (`ops_announcements.py`, Echo). Platform solo emite estados en Mongo y fanout MCP.

## Dot callable (nov 2026)

- ID: `coordination.ops.create_task.v1`
- Módulo: `platform/inneros_core_runtime/capability_gateway_coordination_ops.py`
- Parámetros obligatorios: `assignee`, `title`, `idempotency_key`; recomendados: `objective`, `execution_node`, `repo` / `related_project`

## Dónde cambiar qué (checklist)

- ¿Afecta firma Amazon, intents, PIN, Echo? → **Ambient Guardian** + publicar skill.
- ¿Afecta crear/listar OPS, grants, ntfy? → **Platform** + promover runtime Intel/AMD.
- ¿Afecta ambos? → cambio en platform primero; Atlas solo adaptador (como `ops_decisions.py` hoy).

Copia de referencia para la skill:  
`~/inneros/inneros_core/workspaces/inneros-ambient-guardian-amazon-2026/docs/INNEROS_PLATFORM_BOUNDARY.md` (espejo de este documento).