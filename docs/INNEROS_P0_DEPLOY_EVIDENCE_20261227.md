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

## Procedimiento ejecutado

1. `git push origin cursor/p0-temporal-devswarm-certify-20261226`
2. Intel deploy-clone → checkout rama → `sync_platform_runtime_from_git.sh --apply --expected-sha <SHA>`
3. `rsync` runtime Intel → AMD + `.runtime_git_sha`
4. `apply_canonical_temporal_worker.sh` + `refresh_mcp_profile.py` (sin reinicio del servidor Temporal)
5. `pytest tests/test_p0_temporal_devswarm_reconcile.py`
6. Resubmit: `ops_resubmit_headless_temporal_signal.py --task-id <id> --apply` (una por OPS en verification)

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