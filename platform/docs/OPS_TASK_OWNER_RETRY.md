# Relanzar OPS fallidas (owner)

## Problema

Una OPS en `failed` / `cancelled` / `blocked` quedaba visible solo como terminal, sin camino estándar para ver el motivo y **crear un reintento** con la misma correlación.

## Mecanismo (v1)

| Pieza | Uso |
|-------|-----|
| `ops_task_failure_digest(task_id)` | Por qué falló: admisión, commit, verify, notas |
| `retry_ops_task(task_id)` | Nueva OPS con `supersedes_task_id`, marca la anterior `superseded_by` |
| PWA **Historial** | Botones **Ver por qué** y **Relanzar** en ítems `ops_terminal` |
| API | `GET /api/owner-ops/task-detail?task_id=…` · `POST /api/owner-ops/retry` |

El reintento **no** reutiliza el mismo `task_id`: exige **nueva autorización** en el móvil (igual que una orden nueva), pero conserva `correlation_id`, `source_message_id` y enlaza la cadena `supersedes_task_id`.

Reintentos CreatorCore/coding fijan `admission_profile_override=coding` para evitar falso positivo `delivery_media` / `skip_generic_pytest`.

## Ejemplo CreatorCore

`ops_3d72a497fe48` → **Relanzar** en Historial → nueva `ops_…` → aprobar ntfy → claim Cursor de nuevo.