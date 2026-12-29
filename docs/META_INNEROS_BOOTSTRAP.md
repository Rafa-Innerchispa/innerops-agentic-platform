# Meta / Muse + InnerOS (suscripción de programación, no un quinto IDE)

Muse es **la suscripción de Meta que ya pagas**, en la misma figura que Cursor, Codex y Antigravity: un asiento de programación con créditos propios. InnerOS no te pide sentarte en otra ventana; cuando dices **«mándale a Meta»** o **«mándale a Muse»**, la orden entra al mismo tablero `ops_*` y al buzón `meta`.

| Suscripción que pagas | InnerOS la llama |
|-----------------------|------------------|
| Cursor | `cursor` |
| Codex / ChatGPT | `codex` |
| Antigravity (Google) | `antigravity` |
| **Muse / Meta** | **`meta`** (alias `muse`) |

Cuando Rafael dice **«mándale a Meta»** o **«mándale a Muse»** (chat, PWA o WhatsApp), el sistema:

1. Crea o reasigna la orden con `assignee=meta` (alias `muse` / `muse-code`).
2. Deja el estado `awaiting_meta_claim` y avisa (WhatsApp/Alexa/`meta_owner_order`).
3. Escribe el hilo en el buzón `meta` (fan-out de coordinación).
4. El gasto sale de **tu suscripción Meta/Muse**, igual que Cursor gasta Cursor. InnerOS **no** lanza `muse exec` solo; espera `meta_owner_order` o claim en una sesión Muse ya abierta.

Gemini GCP sigue siendo facturación cloud, no programador. Antigravity ya usa Gemini.

## Arranque (solo si Muse va a tomar la ops)

1. Mismo MCP InnerOS (`ide_ops`, Intel LAN `:8113`) en `~/.config/muse/settings.json` si usas Muse Code.
2. `agent_id=meta` en `register_ide_work_session` y `inneros_resume_ops_task`.
3. `node=windows` y `windows_host_id` si usas el puente laptop.
4. Memoria = Mongo `ops_*` + checkpoint. El chat de Muse no es la verdad.

Desde **Cursor / ChatGPT / WhatsApp** no hace falta abrir Muse: basta **mándale a Muse …** y la cola queda lista.

## Tools MCP (mismo contrato que Cursor)

| Acción | Tool |
|--------|------|
| Listar | `meta_list_claimable_ops_tasks` |
| Autorizar + claim | `meta_owner_order` (owner) o `meta_claim_ops_task` |
| Cerrar | `meta_complete_ops_task` + evidencia + SHA |

Modelo fijado: env `META_OPS_PINNED_MODEL` (fallback `muse-code`). Lane: `meta_interactive`. `do_not_auto_dispatch=true`.

## Qué cubre la suscripción Meta/Muse

- **Suscripción Muse (lo que pagas a Meta):** el asiento de programación. InnerOS la trata igual que Cursor Pro o Codex: `assignee=meta`, claim interactivo, el gasto es de esa suscripción.
- **Muse Wonder / Model API:** créditos extra de API, no el programador. No edita worktrees ni cierra Temporal. Ver `platform/docs/MUSE_SELF_HEALING_HACKATHON_20261102.md`.
- Los créditos de Muse **no** se mezclan con Cursor ni Codex. Cada suscripción paga su propio carril.
