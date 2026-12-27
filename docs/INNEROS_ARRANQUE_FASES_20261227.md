# InnerOS — cómo arrancar por fases (dic 2026)

**Autorización owner:** 2026-12-27 — ejecutar mejoras preferible fallar en staging que en producción comercial plena.

## Fase 1 — Reconciliación y documentación ✅ (repo)

- [x] `docs/INNEROS_OWNER_PROMPTS.md`
- [x] `docs/INNEROS_CARRILES.md`
- [x] `docs/INNEROS_ESTRATEGIA_CONTINUIDAD_20261227.md`
- [x] `docs/INNEROS_ENTREGABLE_CURSOR_20261227.md`
- [x] Enlaces en `AGENTS.md`
- [x] Espejo Notion START HERE (página Prompts enlazada, 2026-12-27)
- [x] Binding `ops_bc3da7f6642e` en Mongo (repo + carril D)

**Sin cambios disruptivos de runtime en Fase 1** salvo despliegue opcional Fase 2.

## Fase 1b — Universal Memory ✅ (repo, dic 2026)

- [x] `docs/INNEROS_UNIVERSAL_MEMORY.md`
- [x] `universal_memory` en `get_coordination_live` + capability `inneros.universal_memory.snapshot.v1`
- [x] Probe `inneros_universal_memory_handoff_probe.py` (contratos; E2E handoff = staging + fencing)
- [ ] Desplegar runtime Intel (rsync) y `certified: true` tras ensayo completo

## Fase 2 — Estabilidad y gates (en curso)

1. [x] Desplegar `ops_verification_fast_lane.py` endurecido a Intel runtime (2026-12-27).
2. [x] `INNEROS_FAST_LANE_*` en Intel `platform/.env` (guards en `deploy/intel/inneros-fast-lane-guards.env`).
3. [~] Reclamar y ejecutar `ops_444b08483101` — **claim** en Intel ✅; código relevo/video en router + tests ✅; deploy/PR pendiente.
4. Integrar fencing recover (PR #416) en rama `ops_3c5cf0199fcd`.
5. Tests regresión fast lane en CI.

**No:** merge main, fleet sync masivo, recover cluster completed sin Dot.

## Fase 3 — Distribución y multi-tenant

1. Workers batch en `inneros-core` `.3` (sin mover Mongo primario).
2. Bench tenants 1→2→5→10 sintético.
3. Cutover ERP solo con plan reversible (`ops_bc3da7`).

## Fase 4 — Prueba aceptación §14

- [x] Probe solo lectura: `platform/scripts/inneros_coexistence_acceptance_probe.py` (9/9 Intel 2026-12-27)
- [ ] Escenario con carga video real IS01 — **staging** o ventana acordada; no pico producción sin autorización.

## Arranque diario (cualquier agente)

```text
1. AGENTS.md + INNEROS_OWNER_PROMPTS.md (si owner humano)
2. inneros_resume_ops_task / agent_context_bootstrap
3. get_coordination_live + ops del carril
4. Trabajo en worktree
5. agent_context_checkpoint
```

## Deploy runtime Intel (fast lane)

```bash
# En Intel, tras pull/rsync de platform:
systemctl --user restart inneros-coordination-cycle.timer  # si aplica
# o solo el drainer tick según instalación local
```

Ruta canónica runtime: `/home/rlopez/inneros/inneros_core/platform/` — verificar `.runtime_git_sha` tras sync.