# Bucle durable OPS — misma `task_id`, sin duplicar

## Diagrama (autoridad)

```
create_ops_task (idempotency_key → task_id estable)
        │
        ▼
Temporal OpsTaskWorkflow  ◄────────────────────────────┐
        │ execute agent (attempt N)                      │
        ▼                                                │
activity_validate_completion_gate                        │
        │                                                │
        ▼                                                │
activity_durable_supervisor_review (LangGraph opcional)    │
        │                                                │
        ├─ PASS técnico → finalize verification (humano) │
        │                                                │
        └─ CHANGES_REQUIRED → Mongo CAS + NATS           │
                 │                                       │
                 ▼                                       │
           espera señal review_retry_authorized          │
           (ntfy / Telegram / Alexa / InnerOS push)      │
                 │                                       │
                 ▼                                       │
      authorize_review_retry (mismo task_id) ────────────┘
```

## No duplicar

| Acción | Cuándo |
|--------|--------|
| `authorize_review_retry` + señal Temporal | `status=changes_required`, `review_recoverable=true` |
| `retry_ops_task` (nueva OPS + `supersedes_task_id`) | Solo terminal irrecuperable o owner pide reemplazo explícito |
| `idempotency_key` en `create_ops_task` | Mismo key → mismo `ops_{hash}` (no segunda fila) |

## Archivos

- `ops_durable_review_loop.py` — Mongo `ops_durable_review_events`, CAS `revision`
- `temporal_workflows.py` — señal `review_retry_authorized`, hasta 3 intentos
- `owner_push_decide.py` / `ops_whatsapp_owner.py` — approve en `changes_required` → resume

## Pruebas

```bash
cd platform && PYTHONPATH=. python -m pytest tests/test_ops_durable_review_loop.py -q
```