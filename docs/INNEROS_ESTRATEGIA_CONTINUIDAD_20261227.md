# INNEROS — Continuidad, estabilidad multi-tenant y distribución de recursos

**Owner:** Rafael López  
**Repositorio principal:** `Rafa-Innerchispa/innerops-agentic-platform`  
**Registrado en repo:** 2026-12-27 (texto estratégico owner + entregable Cursor §16)  
**Modalidad:** Local-first, continuidad de operaciones existentes, implementación incremental y verificable.

## 1. Objetivo estratégico

Consolidar InnerOS como plataforma multi-agente, multi-tenant y multiservidor, manteniendo simultáneamente coordinación/MCP/Temporal, producción CreatorCore, Development Studio, commerce/tenants, ERPNext/Contífico, inferencia multi-cliente, artefactos y notificaciones.

**Un video largo no puede bloquear el resto de la empresa.** No reconstruir infra redundante: inventariar, reutilizar, corregir, certificar.

## 2. Bootstrap obligatorio

1. Leer `AGENTS.md` y contratos de continuidad.  
2. MCP bootstrap / `inneros_resume_ops_task`.  
3. ESTADO VIVO, dossier Notion, criterios originales.  
4. Ops activas, commits, ramas, PR, worktrees, deploy real.  
5. Conflictos y dependencias.  
6. Conservar `task_id` existentes.  
7. Checkpoint antes de cambios.

Si MCP `continuity_unavailable`: último checkpoint persistente + reportar degradación. No inventar contexto ni duplicar ops.

**Ops de referencia (reconciliar antes de nueva ejecución):**

| task_id | Tema |
|---------|------|
| `ops_444b08483101` | Capacidad Intel y relevo AMD |
| `ops_3c5cf0199fcd` | Certificación / criterios originales |
| `ops_9914b601d533` | P0 antigua, changes_required, no reactivar |
| `ops_c8d7e44d0ef3` | Dev Swarm / Temporal P0 |
| `ops_d80de5d135b4` | DOT Event Bridge |
| `ops_bbbd7645b5f1`, `ops_58f652f431de` | GPU / IS01 |
| `ops_bc3da7f6642e` | ERPNext / Proxmox carril D |
| `dev_c41ab878ee13` | Development Studio (localizar sesión) |

## 3–16. Secciones operativas

Las secciones 3–16 del documento owner (carriles, infra `.2`–`.5`, gobernador, multi-tenant, Studio, CreatorCore, artefactos, commerce, certificación, owner UX, plan fases, aceptación §14, restricciones) se implementan según [INNEROS_ARRANQUE_FASES_20261227.md](INNEROS_ARRANQUE_FASES_20261227.md).

**Entregable técnico Cursor (snapshot 2026-12-27):** [INNEROS_ENTREGABLE_CURSOR_20261227.md](INNEROS_ENTREGABLE_CURSOR_20261227.md)

## Verdad operativa (tres dimensiones)

1. **Ejecución** — Temporal, lease, proceso, heartbeat.  
2. **Certificación** — Dot / supervisor / `completion_certification` (incl. `ADMIN_CLOSED_PROVISIONAL`).  
3. **Despliegue** — SHA runtime por nodo.

Mongo `completed` no implica las tres.