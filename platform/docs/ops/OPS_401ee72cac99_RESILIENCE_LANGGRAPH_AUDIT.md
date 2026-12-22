# OPS ops_401ee72cac99 — resiliencia LangGraph / bucle review durable

**Modelo carril:** `composer-2.5-fast` · **Rama worktree:** `cursor/resilience-langgraph-20261221` · **Base main SHA:** `bcf5c5cc` (post PR #397).

Estado global OPS (Mongo 2026-12-21): **`COMPLETED_VERIFIED`** — SHA verificado `77383c58607cb93a3b4780349669e1f0f3071786`; runtime Intel sincronizado. (Notas headless en `evidence.notes` pueden quedar desactualizadas.)

## Auditoría PR #82 / #84 / `GOVERNANCE.md` / `EXECUTION_RESOURCE_AUDIT_20261029.md`

| Commit | Qué introdujo | Estado efectivo hoy |
|--------|----------------|---------------------|
| `2cf5b744` | `temporal_activities.py`, `temporal_workflows.py`, worker, tests | **REUTILIZADO** — Temporal sigue autoridad de ciclo de vida |
| `59af0f32` | Merge PR #82 | Integrado en main |
| `16cf08e9` | Docker sandbox + LangGraph actor-critic en `activity_execute_agent_graph` | **RETIRADO** en `41249cc1` (consolidación coordinación) |

### Por qué LangGraph actor-critic quedó sin uso en ejecución

1. **`langgraph` no está en `platform/requirements.txt`** — import opcional falla en runtime productivo.
2. **Ruta efectiva de ejecución** (`activity_execute_agent_graph` @ main): `execution_binding` → `local_model_router` + `temporal_bounded_executor` (sin `StateGraph`).
3. **`EXECUTION_RESOURCE_AUDIT_20261029.md`** ya documentaba: mencionar LangGraph en la actividad no implica un `StateGraph` vivo; el problema P0 era admisión fuera de banda (guards `execution_resource_guard`).
4. **Checkpointer LangGraph**: nunca se cableó a Mongo/Temporal; el checkpointer canónico es Temporal workflow history + proyección Mongo (`activity_sync_mongo_mirror`).

### Canarios reales vs fixtures

- Canarios P0: `canary_test_type` en `temporal_activities` (`git_head_only`, `successful_diff` con DB `pcdoctor_swarm_canary`, `failed_test`).
- Autopilot/dispatch: tests `test_temporal_canary_isolation_p0.py`, política pytest → `start_task_workflow` prohibido.
- Notify canary: symlink roto `var/ag_notify_canary_latest.json` reparado en esta fase (archivo stub local).

## Matriz existente / reutilizado / nuevo

| Componente | Decisión | Notas |
|------------|----------|-------|
| Temporal `OpsTaskWorkflow` | REUSE_DIRECT | Señal `review_retry_authorized` + bucle hasta 3 intentos (`temporal_workflows.py`); actividad `activity_durable_supervisor_review` |
| LangGraph | REUSE_ADAPT | Solo `langgraph_supervisor_reasoning.py` (razonamiento supervisor) |
| Mongo proyecciones | REUSE_DIRECT | CAS `revision`, colección `ops_durable_review_events` |
| NATS (`durable_coordination_spine.publish_event`) | REUSE_DIRECT | Evento `ops.review.changes_required` |
| MCP (≤25 superficie compacta) | REUSE_DIRECT | Sin herramientas MCP nuevas en esta fase |
| ntfy / Alexa (`ops_owner_decision_registry`) | REUSE_DIRECT | Grants correlacionados; no auto-approve |
| Supervisor AG-47 / informes PCD | NO DUPLICAR 76F4 | Dominio comercial distinto |
| CreatorCore Local Studio | NO DUPLICAR FE48 | QA/assets UI; no supervisor OPS |
| Pydantic AI Evals | NEW_GAP opcional | Sustituido por `ops_task_evals.py` determinista (Apache-2.0) |
| `ops_durable_review_loop.py` | NEW | Bucle review → changes_required → retry_authorized → resume |
| Windows reviewer | REUSE_ADAPT | Cliente bridge Intel (`capability_gateway_windows`) |

## Contradicciones 76F4 / FE48 (sin reset)

| Task | Síntoma | Acción propuesta (dry-run por defecto) |
|------|---------|----------------------------------------|
| `ops_bdac6c9876f4` rev17 `completed` vs review `CHANGES_REQUIRED`, receipt `files_count=0` vs `7` | `reconcile_completed_vs_review_required(..., preserve_commit_sha=d9f47fd…)` | Conservar commit; bajar a `changes_required` recoverable |
| FE48 rev55 PASS impugnado | `reconcile_false_pass_reopen(..., preserve_commit_sha=d256c5a…)` | Reapertura autorizada; no borrar trabajo |

Comando:

```bash
PYTHONPATH=platform python3 platform/scripts/ops_401ee72_reconcile_review.py --dry-run
```

## Pruebas (comandos / salida)

```bash
cd platform
python3 -m venv .venv && . .venv/bin/activate
pip install -q pydantic temporalio pymongo python-dotenv
pip install -q pytest 2>/dev/null || true
PYTHONPATH=. python3 -m unittest tests.test_ops_durable_review_loop tests.test_temporal_ops_engine.TestProtocolMutationGuard -v
```

## Handoff ChatGPT

Ver `var/handoff_ops_401ee72cac99_20261221.json`.

## SHA trabajo

**Commit:** `6ddb4e8e74a76dbd4f0d2450a301e86da92f120e` · rama `cursor/resilience-langgraph-20261221`

**Tests (2026-12-21):** `PYTHONPATH=platform` → `unittest tests.test_ops_durable_review_loop` → **5 passed**, langgraph skip (no paquete); reconcile dry-run contra Mongo vivo → `ops_bdac6c9876f4` contradicción detectada, `ops_3d72a497fe48` conserva `d256c5a`.