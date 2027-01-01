# agent.context.bootstrap.v1

Mecanismo universal de continuidad para ChatGPT, Antigravity, Cursor, Codex, CLI, Dev Swarm y Qwen local.

## Qué reemplaza y qué no

| Antes | Ahora |
|--------|--------|
| Repasar chat largo | `agent_context_bootstrap` |
| Solo Codex: `codex_continuity_checkpoint` | Todos: `agent_context_checkpoint` |
| `bootstrap_context()` genérico (~18k chars) | Bootstrap **por tarea** con presupuesto |

No crea bases nuevas. Usa:

- `/home/rlopez/data/ai_coordination`
- Mongo (`ralfia_ops_tasks`, `inneros_project_dossiers`, `inneros_agent_context_checkpoints`)
- Project Runtime Registry
- Owner Vault (solo referencias, sin secretos en el paquete)

## MCP

```text
agent_context_bootstrap(agent_id, task_id?, project_id?, repo?, context_budget_chars=12000)
agent_context_update(agent_id, task_id?, reason?, persist_ops?, sync_ide_session?)
agent_context_checkpoint(agent_id, task_id, phase, status, next_action, ...)
```

## Inyección automática

- `create_ops_task` → `payload.agent_context_markdown`
- Dev Swarm `dev_swarm_launch_task` → `plan.agent_context_bootstrap_v1`
- Headless Antigravity/Codex → campo `agent_context_markdown` en envelope

## Qwen local (opcional)

Si `INNEROS_BOOTSTRAP_LOCAL_SUMMARIZE=true`, AMD resume el paquete antes de handoff a IDE de pago.

## AGENTS.md

Cada repo activo debe enlazar este doc y la regla: **iniciar con bootstrap, cerrar con checkpoint**.

## Tejido IDE (Intel / AMD / Windows)

Ver [IDE_AGENT_FABRIC.md](IDE_AGENT_FABRIC.md). Frase única:

```text
inneros_resume_ops_task(task_id="ops_…", agent_id="antigravity", local_first=true)
```

Reglas Antigravity: [ANTIGRAVITY_INNEROS_RULES.md](ANTIGRAVITY_INNEROS_RULES.md).