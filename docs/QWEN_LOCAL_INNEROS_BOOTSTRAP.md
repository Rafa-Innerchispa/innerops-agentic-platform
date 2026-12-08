# Qwen local (AMD 1.5) + InnerOS

Contexto inyectado por InnerOS en Dev Swarm / bounded executor (`agent_context_markdown`).

- Orquestación: ChatGPT o `create_ops_task` con `local_dev_swarm`.
- Resumen opcional: `INNEROS_BOOTSTRAP_LOCAL_SUMMARIZE=true` en Intel antes de handoff a IDE externo.

Qwen prepara/resume; Antigravity/Cursor/Codex ejecutan lo complejo con el mismo paquete MCP.