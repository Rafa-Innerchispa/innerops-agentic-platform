# QA local (AMD Qwen) — dossier, ramas y bootstrap

Use this when repetitive checks should not burn Cursor/ChatGPT credits.

## Prerequisites

- MCP Intel `:8102` (profile `coordination` or `ide_ops`).
- AMD vLLM optional for summarization: `INNEROS_BOOTSTRAP_LOCAL_SUMMARIZE=true` on Intel.

## Checklist per project (repeat monthly)

1. `upsert_project_dossier` with `notion_page_url` + `repos[]`.
2. `get_coordination_live` — confirm revision.
3. For each open `ops_*`: `agent_context_bootstrap(agent_id="qwen", task_id="...")` — log `package_digest` and token estimate.
4. `scripts/inneros_branch_hygiene.py` (dry-run) — review `delete_candidates`.
5. `scripts/inneros_branch_ledger.py --repo owner/repo` when `GITHUB_TOKEN` is set.

## Prompt template (Qwen / local CLI)

```text
Eres QA InnerOS. Solo lectura salvo que el owner apruebe. Para project_id=<id>:
lista OPS abiertas, verifica dossier en Mongo vía MCP, compara main SHA con .runtime_git_sha en Intel/AMD,
y reporta ramas activas en active_git_branches. No merges ni deletes sin orden explícita.
```

## Pilot project

Start with **innerops-agentic-platform**, then **inneros-local-studio** (`ops_4b3d6e3ddade`).