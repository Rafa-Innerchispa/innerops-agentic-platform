# InnerOS Universal Memory (transversal)

**Versión:** `inneros.universal_memory.v1`  
**No sustituye** Mongo, Temporal, MCP, Git, checkpoints ni dossiers. **Consolida lectura.**

## Estrategia (owner dic 2026)

| Decisión | Elección |
|----------|----------|
| ¿Nuevo MCP / nueva DB? | **No** — enriquecer Small + Capability Gateway |
| Unidad de verdad | **`ops_*`** |
| Development Studio | Siempre **`ops_*`** (`dev_swarm_launch_task` crea ops; `dev_*` = correlación/sesión) |
| Inbox agente→agente | Notificación; revisar snapshot o bootstrap |
| LLM | No necesario para leer memoria |
| Carriles A–D | Metadata en ops; **misma** infra de memoria |
| Certificación | `certified: false` hasta pasar ensayo handoff (script abajo) |

## Dónde leer

| Necesidad | Mecanismo |
|-----------|-----------|
| Resumen en cada `get_coordination_live()` | Campo `universal_memory` |
| Detalle (ops, leases, checkpoints, capacidad) | Capability `inneros.universal_memory.snapshot.v1` |
| Reanudar trabajo | `agent_context_bootstrap` + `inneros_resume_ops_task` |
| Escribir fase | `agent_context_checkpoint` |
| Revisión en cualquier momento | Snapshot (solo lectura) |
| Cambiar ejecutor | Claim nuevo + lease + fencing + `owner_approved` (no silencioso) |

## Mapa requisito → existente

| Requisito owner | Implementación |
|-----------------|----------------|
| Ops activas/pendientes/terminales | Mongo `ralfia_ops_tasks` + proyección en `get_coordination_live` |
| Carril, tenant, prioridad | `payload.execution_lane`, `tenant_id`, `priority` en snapshot |
| Ejecución / certificación / deploy | Tres bloques en `_ops_projection` |
| Checkpoints | `inneros_agent_context_checkpoints` |
| Capacidad AMD/Intel | `gpu_capacity_state` + `relief-state.json` en snapshot |
| Leases / heartbeats | Campos `claim_token`, `lease_until`, `last_heartbeat_at` |
| Conflictos | `duplicate_execution_anomalies` + `conflicts` en snapshot |
| Studio | Ops creada por `dev_swarm_launch_task`; `parent_ops_id` opcional en payload |

## Código

- Módulo: `platform/inneros_core_runtime/universal_memory.py`
- Registro capability: `capability_gateway_context_engine.py`
- Ensayo aceptación (staging): `platform/scripts/inneros_universal_memory_handoff_probe.py`
- Matriz coherencia 10 casos (0 LLM): `platform/scripts/inneros_agent_coherence_matrix.py`

## Pruebas de aceptación (memoria certificada)

1. Agente A: checkpoint en ops de prueba.  
2. Interrupción / lease expira.  
3. Agente B: claim con fencing; continúa mismos objetivos/worktree.  
4. Token A no escribe estado terminal.  
5. §14: coordinación legible con AMD en video.  
6. Tenant sintético (carril C): aislamiento — fase posterior.

Hasta pasar el ensayo: **`universal_memory.certified` permanece `false`** aunque las tools existan.

## Arranque agente (una línea)

Ver texto completo: [INNEROS_CHAT_ARRANQUE_UNIVERSAL.md](INNEROS_CHAT_ARRANQUE_UNIVERSAL.md). Cada `agent_context_bootstrap` incluye instrucciones compactas que apuntan ahí.

```text
get_coordination_live() → universal_memory.detail_capability si hace falta detalle;
inneros_resume_ops_task(task_id="ops_…") → trabajo; checkpoint al cerrar fase.
```