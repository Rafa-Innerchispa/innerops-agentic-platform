# Notion sin basura — qué sí y qué no

## Las 3 capas (diseño del proyecto)

| Capa | Qué va | Basura |
|------|--------|--------|
| **Mongo + dossier** | Resumen, bloqueos, **ramas en trabajo**, OPS, checkpoints | No cada línea de chat |
| **ai_coordination** | Handoffs, INBOX, ESTADO_VIVO | No duplicar todo Notion |
| **Notion** | 1 página por proyecto + comentarios de hitos | No volcar repos enteros |

## `notion_push_doc` — cuándo usarlo

Solo para **documentos importantes** (runbook, handoff largo, spec).  
**No** lo uses para cada commit ni cada chat.

Lo normal al día a día:

- `upsert_project_dossier` (mapa del proyecto + URL Notion)
- Comentarios automáticos en esa página cuando hay OPS / checkpoint (si pusiste `notion_page_url`)

## Ramas en el aire

- Cada `create_ops_task` con `work_branch` registra la rama en el dossier (`active_git_branches`).
- Inventario GitHub masivo: `docs/INNEROS_BRANCH_LEDGER.md` (regenerar con `scripts/inneros_branch_ledger.py`).
- MCP: `register_project_branch` si abres rama a mano.