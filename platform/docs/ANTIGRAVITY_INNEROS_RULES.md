# Antigravity + InnerOS (pegar en reglas del proyecto)

Al iniciar **cualquier** chat nuevo con MCP InnerOS conectado (Intel `192.168.1.4:8102` o espejo Vultr):

1. No uses el historial del chat como memoria del proyecto.
2. Si el usuario escribe `InnerOS:` o menciona `ops_…`, llama **`inneros_resume_ops_task`** con ese `task_id` y `agent_id=antigravity`.
3. Si pide Local First, deja `local_first=true`.
4. Ejecuta los `ordered_steps` del resultado (claim → trabajo → checkpoint).
5. Al terminar fase: **`agent_context_checkpoint`** y **`antigravity_complete_ops_task`** con evidencia real.
6. Secretos: **`owner_vault_*`** — nunca en el chat.

Windows: mismo flujo; opcional `windows_host_id=ralphi-lenovo` y `node=windows`.