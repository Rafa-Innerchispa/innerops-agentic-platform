# Agente GitLab ContributorOps — operación real (Notion / InnerOS)

**Audiencia:** Rafael, ChatGPT, Cursor  
**Alcance:** Solo GitLab (upstream `gitlab-org/gitlab` + fork `rafagye` / community). No OPS generales, no otros repos.  
**Objetivo demo:** Ciclo **inicio → fin** sin revisión manual del owner (scout → implementar → push → MR → mantener CI).

---

## ¿La “estructura de agentes” complica la vida o ayuda?

| Pregunta | Respuesta corta |
|----------|-----------------|
| ¿Es solo para GitLab? | **No.** Bootstrap/checkpoint/registry son el **mismo chasis** que Cursor, Codex y coordinación OPS. |
| ¿Es obligatorio memorizar 12 capas? | **No.** Para este agente bastan **5**: identidad `gitlab-contributorops-agent`, manifiesto, política GitLab, tick Intel, evidencia en `var/gitlab_contributorops/`. |
| ¿Coordina mal hoy? | Mongo/MCP vive (311 OPS abiertas = **otro carril**). La coordinación **no** falla por falta de “alma”; falla si **no hay fase 1 clara** (esto se corrige abajo). |
| ¿Te ayuda con el problema grande? | **Sí, si lo usas como contrato único** entre chats; **no** si lo tratas como documentación extra sin timers ni scout. |

**Este agente es la demostración** de un carril acotado bien hecho; el chasis universal se **reutiliza**, no se reinventa por gusto.

---

## Fases del pipeline (lo que “tiene que hacer”)

### Fase 1 — Capturar oportunidades (NUEVO en código)

| Qué | Quién |
|-----|--------|
| Buscar issues abiertos en `gitlab-org/gitlab` (search + labels env) | `gitlab_contributorops_opportunity_scout.capture_opportunities` |
| Descartar si **otro** tiene MR abierto o assignee ajeno | `issue_competition_check` |
| Descartar si **nosotros** ya tenemos MR abierto | `issue_work_duplicate_check` |
| Encolar en `contributions.json` (`phase: queued`, `source: scout`) | Intel workspace agente |

**Variables (Intel `.env` o unit systemd):**

- `GITLAB_CONTRIBUTOROPS_SCOUT=1` (default on en tick)
- `GITLAB_CONTRIBUTOROPS_SCOUT_SEARCH=community contribution` (ajustable)
- `GITLAB_CONTRIBUTOROPS_SCOUT_LABELS=` (opcional, ej. etiquetas community)
- `GITLAB_CONTRIBUTOROPS_SCOUT_AUTO_START=1` → lanza **1** `bootstrap_quick_win_issue` por tick
- `GITLAB_CONTRIBUTOROPS_SCOUT_AUTO_START_MAX=1`

### Fase 2 — Enriquecer manifiesto

Correo GitLab → Mongo → `manifest_sync` añade URLs de MR/issue.

### Fase 3 — Vigilar y mantener

`contributorops watch-once` + autopilot: reparar CI, re-review, comentario en MR.

### Fase 4 — Forja repos (GitHub canónico + espejo GitLab)

`repo_forge_agent` — inventario; **no** crea proyectos basura (`REPO_FORGE_CREATE_GITLAB_PROJECTS=0`).

---

## RACI (una página)

| Paso | Responsable |
|------|-------------|
| Elegir labels/search finos | Owner (una vez) |
| Scout + encolar | Tick autónomo Intel |
| Decidir “contestado” | API GitLab (competition check) |
| Implementar código | Dev Swarm (AMD) |
| Push + MR | LEP + `local_gitlab_plane` |
| Avisos owner | ntfy digest (informar; no aprobar cada MR si auto-start on) |
| Merge en upstream | Maintainers GitLab (humano externo) |

---

## Estructura mínima (nomenclatura que cualquier agente InnerOS comparte)

| Artefacto | GitLab agent |
|-----------|--------------|
| `project_id` registry | `gitlab-contributorops-agent` |
| Runbook | `platform/docs/GITLAB_CONTRIBUTOROPS_MCP_RUNBOOK.md` |
| Manifiesto trabajo | `workspaces/.../contributions.json` |
| Estado último tick | `var/gitlab_contributorops/last-autonomous-tick.json` |
| Timer | `inneros-gitlab-contributorops-autonomous.timer` |
| Política | `gitlab_contributor_policy.py` + LEP |

Cursor/Codex usan el **mismo** bootstrap (`AGENTS.md` paso 0); este agente **no** sustituye eso en otros carriles.

---

## Intel / AMD (paridad)

| Nodo | Rol |
|------|-----|
| **Intel** | Tick forja+GitLab, Gmail, scout, fleet pull `main` |
| **AMD** | Mismo `platform/` por rsync; Dev Swarm ejecuta Ruby; **sin** tick duplicado |

Script: `ensure_repo_forge_timers.sh` + `sync_platform_fleet_from_main.sh` (verifica SHA igual).

---

## Pendientes para “dejarlo copiado” en producción

1. **Push GitHub `main`** con scout + timers + ensure scripts (Windows repo).
2. **Intel:** `bash scripts/sync_platform_fleet_from_main.sh` (o esperar self-heal).
3. Verificar: `systemctl --user list-timers inneros-gitlab-contributorops-autonomous.timer`
4. Leer: `var/gitlab_contributorops/last-autonomous-tick.json` → clave `opportunity_scout`.
5. Workspace agente clonado en Intel: `gitlab-contributorops-agent` con `contributorops` CLI.
6. Ajustar `GITLAB_CONTRIBUTOROPS_SCOUT_LABELS` si hace falta acotar issues.
7. Espejo GitLab `main` non-FF — reconciliar aparte (soberanía).
8. **Rotar contraseña SSH** si se compartió en chat (usar solo llave pública).

---

## Cómo arrancar hoy (comando Intel)

```bash
export GITLAB_CONTRIBUTOROPS_SCOUT=1
export GITLAB_CONTRIBUTOROPS_SCOUT_AUTO_START=1
~/inneros/inneros_core/platform/venv/bin/python3 \
  ~/inneros/inneros_core/platform/scripts/gitlab_contributorops_autonomous_tick.py
```

Éxito fase 1: JSON con `opportunity_scout.queued` ≥ 1 o `started` con bootstrap ok.

---

**Canon orden:** GitHub `main` → runtime Intel → rsync AMD → Mongo evidencia → esta página Notion (espejo humano).