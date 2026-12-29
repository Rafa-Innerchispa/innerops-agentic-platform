# Meta (Windows IDE / CLI) + InnerOS

Carril simétrico a Cursor / Codex / Antigravity / Gemini. **No** es Muse Wonder (créditos de Model API).

## Arranque

1. Conectar el mismo MCP InnerOS (`ide_ops`, Intel LAN `:8113`).
2. `agent_id=meta` en `register_ide_work_session` y `inneros_resume_ops_task`.
3. `node=windows` y `windows_host_id` si usas el puente laptop.
4. Memoria = Mongo `ops_*` + checkpoint. El chat de Meta no es la verdad.

## Tools MCP (mismo contrato que Cursor)

| Acción | Tool |
|--------|------|
| Listar | `meta_list_claimable_ops_tasks` |
| Autorizar + claim | `meta_owner_order` (owner) o `meta_claim_ops_task` |
| Cerrar | `meta_complete_ops_task` + evidencia + SHA |

Modelo fijado: env `META_OPS_PINNED_MODEL`. Lane: `meta_interactive`. `do_not_auto_dispatch=true` (nunca headless de pago).

## Muse Wonder vs Meta Clean

- **Meta Clean / AI Studio:** IDE que reclama `ops_*` como Cursor. Este documento.
- **Muse Wonder 1.0:** Model API (créditos). Especialista con grant del owner (`owner_vault:model_api_provider/meta_model_api_key`). No edita worktrees ni cierra Temporal. Ver `platform/docs/MUSE_SELF_HEALING_HACKATHON_20261102.md`.
- Los créditos Muse **no** se transfieren a Cursor/Codex. Se gastan en llamadas Meta Model API, o —si eliges Muse como modelo *dentro de Cursor*— en la suscripción de Cursor.

PowerShell: conectar MCP según tu instalación; luego resume/bootstrap por `task_id`.
