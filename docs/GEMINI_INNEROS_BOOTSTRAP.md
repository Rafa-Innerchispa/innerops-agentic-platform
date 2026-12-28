# InnerOS — arranque Antigravity (copiar a ~/.gemini/GEMINI.md)

Memoria del proyecto = **InnerOS**, no este chat.

**Arranque universal (todos los agentes):** [INNEROS_CHAT_ARRANQUE_UNIVERSAL.md](INNEROS_CHAT_ARRANQUE_UNIVERSAL.md) — copiar a `~/.gemini/GEMINI.md` si Antigravity no lee el repo.

## Al abrir cualquier chat o CLI

1. MCP InnerOS conectado (`192.168.1.4:8102` o espejo Vultr).
2. Si el usuario dice `InnerOS:` o `ops_…` → **`inneros_resume_ops_task`** con ese `task_id` y `agent_id=antigravity`.
3. Si solo es un proyecto → **`agent_context_bootstrap`** con `project_id`.
4. **Local First** → `local_first=true`; no headless cloud en coding.
5. Tras cada fase → **`agent_context_checkpoint`** + completar OPS con evidencia real.
6. Secretos → **`owner_vault_*`** nunca en el chat.

## No repitas

`bootstrap_context`, `00_LEER_PRIMERO.md`, `HUB/ESTADO_VIVO.md` — el bootstrap MCP ya los condensa.

Repo: `platform/docs/ANTIGRAVITY_INNEROS_RULES.md`