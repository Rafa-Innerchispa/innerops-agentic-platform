# human_task_id (alias humano canónico)

El propietario opera por **`human_task_id`**; el sistema conserva `task_id`, `correlation_id`, `workflow_id`, `run_id`.

## Mensaje (`msg_`) vs OPS (`ops_`)

| ID | Qué es | Dónde lo ves |
|----|--------|----------------|
| `msg_…` | Mensaje durable en el tablón (ChatGPT, Cursor, antigravity) | ChatGPT al decir “orden enviada” / mensaje creado |
| `ops_…` | Orden formal con Temporal, autorización y claim | Panel InnerOS Owner, ntfy, Mongo `ralfia_ops_tasks` |
| `human_task_id` / ref | Nombre humano estable para el mismo trabajo | Primera parte de `owner_reference_line` |

**Regla:** Una OPS puede (y debería) enlazar el mensaje con `source_message_id`. ChatGPT debe citar al owner el campo **`owner_say_to_user_es`** o **`owner_reference_line`** devuelto por `create_ops_task`. Si solo hay `msg_` y no hay OPS aún, el panel de autorizaciones no mostrará nada hasta `create_ops_task`.

## Campos

- `human_task_id` / `task_alias` (espejo) en `ralfia_ops_tasks`
- Herencia: mismo `correlation_id`, `parent_task_id`, `supersedes_task_id`

## Superficies

- WhatsApp: primera línea `[ALIAS]`, OPS actual abajo
- `list_ops_tasks(human_task_id=..., group_by_human=True)`
- Búsqueda WhatsApp: `CONFIRMAR` sigue usando sufijo `ops_`; alias resuelve vía `find_tasks_by_human_task_id`

## Migración

```bash
platform/scripts/backfill_human_task_ids.py --days 45 --apply
```

## Caso AMD-LEAGUE-WRAPUP

- `correlation_id`: `amd-ai-league-umbrella-20261019`
- `ops_8dc1dbe7eddd` (Dev Swarm, histórico)
- `ops_84c81dfcc896` (Antigravity)
