# Codex + InnerOS (AGENTS.md / instrucciones CLI)

Igual que Cursor y Antigravity:

- Inicio: `inneros_resume_ops_task(task_id=..., agent_id=codex)` o `agent_context_bootstrap`.
- Claim: `codex_claim_ops_task`.
- Cierre: `agent_context_checkpoint` + `codex_complete_ops_task`.

MCP: perfil `ide_ops` en InnerOS Intel :8102.