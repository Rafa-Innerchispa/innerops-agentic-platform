# InnerOS Context Engine — índice por agente

| Agente | Arranque persistente | MCP al trabajar |
|--------|----------------------|-----------------|
| Antigravity | `~/.gemini/GEMINI.md` ← [docs/GEMINI_INNEROS_BOOTSTRAP.md](../../docs/GEMINI_INNEROS_BOOTSTRAP.md) | `inneros_resume_ops_task` |
| Antigravity CLI | `AGENTS.md` + `GEMINI.md` en repo | igual |
| Cursor | `.cursor/rules/inneros-context-bootstrap.mdc` | `agent_id=cursor` |
| Codex | `AGENTS.md` + [docs/CODEX_INNEROS_BOOTSTRAP.md](../../docs/CODEX_INNEROS_BOOTSTRAP.md) | `agent_id=codex` |
| Meta | [docs/META_INNEROS_BOOTSTRAP.md](../../docs/META_INNEROS_BOOTSTRAP.md) | `agent_id=meta` |
| ChatGPT móvil | Perfil `chatgpt_compact` (25 tools) | `bootstrap_context` + `capability_invoke` (`agent.context.bootstrap.v1`, `inneros.resume_ops_task.v1`, `project.handoff.get.v1`, …) |
| Qwen AMD | Inyección InnerOS | Dev Swarm / payload |

Capacidades núcleo: `agent.context.bootstrap.v1`, `inneros.resume_ops_task.v1`.

**Archivos pequeños** — el detalle vive en Mongo + dossier + checkpoints, no en GEMINI.md gigante.