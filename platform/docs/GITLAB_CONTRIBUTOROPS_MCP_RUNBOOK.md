# GitLab ContributorOps — runbook MCP (ChatGPT / Carril GitLab)

**Correlación:** `gitlab-contributorops-20261001`  
**Endpoint:** `https://mcp.pcdoctor.ai/router/mcp` (perfil `chatgpt_compact`)

Cursor habilita el camino; **tú ejecutas** las tools y interpretas resultados (no sustituir al agente humano/ChatGPT).

## 1. Bootstrap (obligatorio)

```text
project_runtime_bootstrap(
  project_id="gitlab-contributorops-agent",
  repo="Rafa-Innerchispa/gitlab-contributorops-agent",
  node="primary",
  correlation_id="gitlab-contributorops-20261001",
  dry_run=true
)
```

Repetir con `dry_run=false` solo cuando el dry-run devuelva `ok: true` y tengas carril/approval.

Fork GitLab upstream (runner/gitlab):

```text
project_runtime_bootstrap(
  project_id="gitlab-runner",
  repo="rafagye/gitlab-runner",
  node="primary",
  correlation_id="gitlab-contributorops-20261001",
  dry_run=true
)
```

## 2. Estado y alineación Git

```text
project_runtime_status(
  project_id="gitlab-contributorops-agent",
  node="primary"
)
```

## 3. MR ContributorOps (read-only / gobernanza)

En runtime autorizado (no desde laptop random):

```bash
python3 platform/scripts/gitlab_contributorops_mr.py --help
```

Modos típicos: inspección de MR, sync de handlers MCP — **sin imprimir tokens**. El PAT se resuelve server-side (`local_gitlab_plane`).

## 4. Coordinación

```text
create_agent_message(
  target_agent="notion",
  message_type="message",
  correlation_id="gitlab-contributorops-20261001",
  title="[GitLab][STATE] …",
  body="STATE: …\nEVIDENCE: …\nNEXT: …"
)
```

## 5. Upstream `gitlab-org/gitlab` (read/fetch) + fork de escritura

Política enforced en `local_execution_plane` + `gitlab_contributor_policy`:

| Remoto | URL | Push |
|--------|-----|------|
| `upstream` | `https://gitlab.com/gitlab-org/gitlab.git` | **Prohibido** |
| `origin` | fork autenticado (hoy: `gitlab-community/gitlab-org/gitlab`) | Permitido en ramas `chatgpt/*`, `codex/*`, … |

Preflight (identidad API, glab, fork, issue sin duplicado):

```bash
python3 platform/scripts/gitlab_contributorops_preflight.py --issue 631702
```

Carril Dev Swarm (MCP Small):

```text
dev_swarm_scope_status(repo="gitlab-org/gitlab")
dev_swarm_launch_task(repo="gitlab-org/gitlab", objective="…", dry_run=true)
local_exec_acquire_lock → local_exec_prepare_repo → local_exec_create_worktree
→ patch/tests → local_exec_commit_branch → local_exec_push_branch(remote="origin")
→ create_draft_merge_request(source=community fork, target=gitlab-org/gitlab)
```

## Errores comunes

| Error | Causa | Acción |
|-------|--------|--------|
| `project_not_registered` | Falta entrada en Project Runtime Registry | Merge PR registry o `project_runtime_migrate_existing` en ops |
| `tool_not_allowed_for_profile` | Tool fuera de `chatgpt_compact` | Usar `project_runtime_bootstrap` (ya en compact) |
| `remote_url_not_allowlisted` | URL remota no permitida | Usar `repo` GitHub allowlisted; no inventar remotes |
| `repo_not_allowlisted` / `repo_owner_not_allowlisted` | Repo lógico no mapeado | Usar `gitlab-org/gitlab` o `gitlab-community/gitlab-org/gitlab` |
| `upstream_push_forbidden` | Intento de push a upstream | Push solo a `origin` (fork) |
| `duplicate_work_on_issue` | MR abierto del autor en el issue | Reusar rama/MR existente |

## Fase 1 — Captura de oportunidades (scout)

Módulo: `gitlab_contributorops_opportunity_scout.capture_opportunities`.

1. Lista issues abiertos en `gitlab-org/gitlab` (`GITLAB_CONTRIBUTOROPS_SCOUT_SEARCH` / `SCOUT_LABELS`).
2. Filtra: sin MR ajeno abierto (`issue_competition_check`) ni MR propio duplicado.
3. Añade a `contributions.json` con `phase: queued`, `source: scout`.
4. Si `GITLAB_CONTRIBUTOROPS_SCOUT_AUTO_START=1`, arranca **hasta** `SCOUT_AUTO_START_MAX` issues con `bootstrap_quick_win_issue`.

Handbook Notion: `docs/GITLAB_CONTRIBUTOROPS_AGENT_NOTION_20261222.md` → `python3 platform/scripts/push_gitlab_contributorops_notion.py`.

## Tick autónomo (Intel, cada ~15 min)

**Unit:** `inneros-gitlab-contributorops-autonomous.timer` → `repo_forge_dual` (`gitlab_contributorops_autonomous_tick.py`).

**Sí hace siempre (mientras el timer esté activo y vault GitLab/Gmail responda):**

- Estado forja GitHub + GitLab + digest ntfy (sin pedir aprobación).
- Sincronía manifiesto `contributions.json`, correo, `watch-once` sobre MRs/issues del manifiesto.
- Reparación automática de MRs **ya tuyos** cuando el watch marca `auto_action=repair` (ramas `chatgpt/*`, `codex/*`, …) vía Dev Swarm.
- Comentario re-review cuando CI vuelve a verde (`GITLAB_CONTRIBUTOROPS_AUTO_REREVIEW`).

**No hace:**

- No vacía la cola general de `ops_*` de InnerOS (311+ tareas); eso es AG-61/62, Cursor, Codex, etc.
- No abre issues upstream al azar: solo issues en manifiesto / email / eventos GitLab ya vinculados.
- No crea proyectos vacíos en GitLab salvo `REPO_FORGE_CREATE_GITLAB_PROJECTS=1`.
- No empuja `main` a GitLab salvo `REPO_FORGE_AUTO_PUSH_MAIN=1` (riesgo; default off).

**AMD:** recibe el mismo código `platform/` por fleet rsync; el tick corre **solo en Intel** para no duplicar ntfy ni Gmail.
