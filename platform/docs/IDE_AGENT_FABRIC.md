# Tejido IDE (Intel, AMD, Windows)

## Agentes soportados

`antigravity`, `cursor`, `codex`, `gemini`, `meta`, `chatgpt`, `qwen`, `dev_swarm`, `cli`

## Nodos

| Nodo | Dónde |
|------|--------|
| `intel` | Servidor 1.4 — MCP, Mongo, coordinación |
| `amd` | Servidor 1.5 — Qwen / Dev Swarm |
| `windows` | Laptops con IDE + puente `ralfia_windows_bridge_*` |

## MCP

- `register_ide_work_session` — al abrir IDE en un proyecto
- `inneros_resume_ops_task` — frase única de recuperación
- `ide_agent_fabric_status` — sesiones activas

## Notion

Cada evento (`ops_created`, `resume_ops_task`, `agent_context_checkpoint`) se registra en Mongo `inneros_project_activity_log` y, si el dossier tiene `notion_page_url`, comentario en esa página.

## Reglas por IDE

- Antigravity: [ANTIGRAVITY_INNEROS_RULES.md](ANTIGRAVITY_INNEROS_RULES.md)
- Cursor/Codex: `AGENTS.md` paso 0 + `agent_context_bootstrap`