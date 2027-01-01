# OPS ops_e358053a6459 — orden de rescate canónica

**Modelo:** `composer-2.5-fast`  
**Rama worktree:** `cursor/ops-e358053a6459`  
**Repo validado:** `Rafa-Innerchispa/innerops-agentic-platform`

## Alcance consolidado (mensajes)

| message_id | Rol en rescate |
|------------|----------------|
| `msg_85a9831d908188af` | **Primario (implementación):** reparar admisión Dev Swarm, resolución repo, clasificación coding vs `email_ops_backlog`, recuperación sin duplicar OPS; correlación `ops_0acba9c44dba`. |
| `msg_fbb0b4deb3faba60` | **Complemento (diagnóstico, sin duplicar código):** NTFY, atención owner, créditos Cursor, deep links — inventariar servicios existentes; **no** abrir segunda implementación paralela; coordinar con esta sesión. |

## Cadena de tareas (orden estricto)

1. **ops_e358053a6459** (esta sesión, `in_progress`, claim Cursor owner-approved) — cambios de plataforma + reconciliación documentada.
2. **ops_0acba9c44dba** (`blocked`, rev 2) — repo canónico plataforma; corrección regresión que originó `ops_ce93759f7dbc`; **no** re-dispatch hasta cerrar código y recovery auditado.
3. **ops_ce93759f7dbc** (`waiting_for_binding`, rev 2) — Health OS / Dev Swarm AMD; **solo** reactivar tras registry + binding `health-os` y datos sintéticos.

## Evidencia pre-rescate

| Artefacto | Resultado |
|-----------|-----------|
| `exec_a096f87c4218` (`coordination.ops.recover_task.v1`, dry-run implícito) | `WORKFLOW_STILL_RUNNING` en `ops_task:ops_0acba9c44dba`, **sin lease activo**, `repo_override` válido → `innerops-agentic-platform` |
| Mongo `ops_0acba9c44dba` | `repo` erróneo `Rafa-Innerchispa/inneros-coordination`, `claim_error=repo_not_allowlisted` |
| Mongo `ops_ce93759f7dbc` | `email_ops_backlog` por keywords Outlook; lane `agent_ops` degradado |

## Reconciliación explícita (OPS originales, una sola ejecución)

| `task_id` | Síntoma Mongo | Reparación en esta rama (código/registry) | Post-merge Intel (**no** duplicar worker) |
|-----------|---------------|-------------------------------------------|-------------------------------------------|
| `ops_0acba9c44dba` (rev 2, `blocked`) | Slug `inneros-coordination` no allowlisted; Temporal RUNNING huérfano (`exec_a096f87c4218`) | `repair_misclassified_task` → `innerops-agentic-platform`; `recover_single_ops_task` acepta `stale_temporal_shell` sin lease; alias registry `inneros-coordination` | `recover_task.v1`: `dry_run=true` → `stale_temporal_shell=true`; luego `dry_run=false`, `re_dispatch=false`, `repo_override` canónico |
| `ops_ce93759f7dbc` (rev 2, `waiting_for_binding`) | `email_ops_backlog` falso positivo (Outlook en checklist) | `preserves_product_coding_despite_email_keywords` + hygiene `repair_misclassified_task`; registry `health-os` | Dev Swarm `repair_misclassified_task` en ciclo hygiene; binding `health-os` antes de dispatch AMD |

**Correlación mensajes:** `msg_85a9831d908188af` posee la implementación (filas anteriores). `msg_fbb0b4deb3faba60` queda en inventario reuse-only (ver abajo); **no** abre segunda rama ni segundo dispatch.

## Acciones canónicas (sin ejecución duplicada)

| Paso | Acción | Duplica ejecución |
|------|--------|-------------------|
| A | Código: `preserves_product_coding_despite_email_keywords`, hints `inneros-coordination`→plataforma, registry `health-os` controlado | No |
| B | `repair_misclassified_task` / hygiene: quitar `email_ops_backlog` en Health OS; mapear repo coordinación | No |
| C | Recovery `ops_0acba9c44dba`: preflight con `stale_temporal_shell` → terminar workflow RUNNING huérfano, luego transición auditada; **`re_dispatch=false`** hasta owner confirme Health lane | No (termina shell, no segundo worker activo) |
| D | Health OS: binding OK + `waiting_for_binding` limpio; Dev Swarm AMD en ciclo normal post-merge | Una sola generación |

## Comandos de verificación (local)

```bash
cd platform
PYTHONPATH=. pytest -q tests/test_dev_swarm_repo_inference.py::DevSwarmRepoInferenceTests::test_health_os_outlook_importer_stays_dev_coding_not_email_backlog \
  tests/test_ops_task_recovery.py -k 'revision_mismatch_running_workflow or stale' \
  tests/test_ops_execution_class_admission.py -k rescue
```

**Validación sesión (`composer-2.5-fast`, worktree `cursor/ops-e358053a6459`):** `test_ops_execution_class_admission.py -k rescue` → 2 passed (hygiene `ops_0acba9c44dba` + `ops_ce93759f7dbc`). Recovery stale-shell cubierto en `test_rejects_revision_mismatch_running_workflow_and_terminal_task` (requiere deps `platform/requirements.txt`).

## Estado objetivo post-merge

- `ops_0acba9c44dba`: `queued` o `awaiting_cursor_claim` con `repo=Rafa-Innerchispa/innerops-agentic-platform`, sin workflow RUNNING huérfano.
- `ops_ce93759f7dbc`: `waiting_for_binding` con `coordination_bucket≠email_ops_backlog`, `execution_lane=local_dev_swarm`, registry `health-os` resoluble.
- Notificaciones NTFY/créditos (`msg_fbb0b4deb3faba60`): backlog de seguimiento documentado, implementación diferida a fase explícita owner.

## Seguimiento `msg_fbb0b4deb3faba60` (sin código nuevo en rescate)

Inventario **reuse** — no abrir segunda implementación en paralelo a `msg_85a9831d908188af`:

| Necesidad | Superficie existente en repo |
|-----------|------------------------------|
| Owner push / ntfy | `platform/docs/ECOSYSTEM_RESILIENCE_V1.md`, timers `inneros-ecosystem-self-heal`, unidad `inneros-ntfy.service` |
| Grants y deep links aprobación | `inneros_core_runtime/ops_owner_approval_ha.py`, registry decisión owner |
| Créditos / conservación IDE | `inneros_core_runtime/ops_credit_guard.py`, `inneros_store_cursor_api_key.py` |
| Scripts notify canary | `platform/scripts/ralfia_notify.py`, `setup_notifications.py` |

**Post-merge OPS:** tras merge de esta rama, ejecutar en Intel (Mongo + Temporal) recovery auditado de `ops_0acba9c44dba` con `coordination.ops.recover_task.v1`: `expected_revision=2`, `repo_override=Rafa-Innerchispa/innerops-agentic-platform`, `dry_run=true` → preflight debe mostrar `stale_temporal_shell=true` (caso `exec_a096f87c4218`); luego `dry_run=false`, `re_dispatch=false`, `idempotency_key` único. Hygiene admission para `ops_ce93759f7dbc` vía `repair_misclassified_task` en ciclo Dev Swarm (sin segundo dispatch manual).