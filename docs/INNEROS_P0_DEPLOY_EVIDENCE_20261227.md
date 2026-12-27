# P0 Temporal / Dev Swarm — despliegue y evidencia (2026-12-27)

**OPS principal:** `ops_c8d7e44d0ef3` · checkpoint worktree `7f8e9a8a` + pin/resubmit encima  
**Handoff Dot (Notion):** https://app.notion.com/p/443cb2deeb0f81ce9a9dd6cd08f75e17  
**Rama Git:** `cursor/p0-temporal-devswarm-certify-20261226`

## Qué se despliega

- `ops_model_pin.py` — `local-first-handoff` no bloquea cierre Composer.
- `ops_governed_headless_completion.py` + `scripts/ops_resubmit_headless_temporal_signal.py` — resubmit gobernado de `cursor_execution_complete`.
- Reconciliación zombie/lifecycle/temporal executor (`7f8e9a8a` + extras).
- Tests: `platform/tests/test_p0_temporal_devswarm_reconcile.py`.

## Nodos

| Nodo | IP | Runtime |
|------|-----|---------|
| Intel | 192.168.1.4 | `/home/rlopez/inneros/inneros_core/platform` |
| AMD | 192.168.1.5 | mismo path (rsync desde Intel) |

## Procedimiento ejecutado (2026-12-27 ~02:06 UTC)

| Paso | Resultado |
|------|-----------|
| Git push | `66300fa36b399dac229277eb104ed81ba3f68fb1` en `origin/cursor/p0-temporal-devswarm-certify-20261226` |
| Runtime Intel sync | `SYNC_OK` + backup tar en `var/runtime_sync_backups/` |
| Paridad AMD | rsync OK, `.runtime_git_sha` = mismo SHA |
| Pytest P0 | **7 passed** Intel y AMD |
| Workers | `apply_canonical_temporal_worker` active (Intel + AMD); MCP profile refreshed |
| Resubmit Temporal | `ops_c8d7e44d0ef3`, `ops_bbbd7645b5f1`, `ops_58f652f431de`, `ops_d80de5d135b4` → señal `cursor_execution_complete` OK; `ops_23e50ec3d774` ya tenía `completion_submitted` |
| Notion | `push_all_coordination_notion.py` ejecutado desde Intel (vault `NOTION_*` en `.env`) |

Tras resubmit, workflows seguían **RUNNING** hasta que el worker procese la señal (revisar `close_time` en minutos). No se reinició el servidor Temporal.

## Órdenes en verification (cluster 26-dic)

| task_id | checkpoint |
|---------|------------|
| ops_c8d7e44d0ef3 | 7f8e9a8a |
| ops_23e50ec3d774 | 16c64a0c |
| ops_bbbd7645b5f1 | 18c04b23 |
| ops_58f652f431de | 7c1a99da |
| ops_d80de5d135b4 | 5cf8e5b1 |

## Notion

Re-sync cuando MCP/coordination viva: `PYTHONPATH=. venv/bin/python3 scripts/push_all_coordination_notion.py` en Intel (requiere `NOTION_*` en `platform/.env`, no en git).

Este archivo es copia durable en Git para reinstalar desde cero sin depender del chat.