# Cola de rescate — innerops-agentic-platform

Actualizar tras cada merge a `main`. No borrar ramas de esta lista sin PR o cherry-pick.

## Ya en `main` (solo limpiar remoto)

Ramas cuyo tip está en historial de `main` pero el remoto sigue vivo: usar `scripts/inneros_branch_hygiene.py` (dry-run primero).

## Integrar ahora (trabajo real pendiente)

| Prioridad | Rama / PR | Acción |
|-----------|-----------|--------|
| P0 | [PR #350](https://github.com/Rafa-Innerchispa/innerops-agentic-platform/pull/350) | Merge: ramas activas en dossier + docs |
| P0 | [PR #340](https://github.com/Rafa-Innerchispa/innerops-agentic-platform/pull/340) | Retarget a `main`; cherry-pick routing Studio |
| P1 | `fix/ag60-home-truth-20261009` | Abrir PR → revisar Bellini AG-60 |
| P1 | `cursor/fleet-canary-matrix-a8d4`, `cursor/mcp-router-failover-intel-primary-a8d4` | Diff vs `main`; cherry-pick si único |
| P2 | PRs zombie #23, #28, #42, #99, #118, #126, #127, #119, #152 | Cerrar o rehacer desde `main` |

## No rescatar en bloque

- `HISTORIA_SEPARADA` / `chatgpt/innerops-bootstrap-*` / ramas con >500k deletions vs `main`: archivar, no merge.

## Memoria central (proyecto)

- `project_id`: `innerops-agentic-platform`
- Notion: https://www.notion.so/e41dd9be81844f25a3cde4447c600e07
- Tras #350: cada OPS con `work_branch` alimenta `active_git_branches` en Mongo.