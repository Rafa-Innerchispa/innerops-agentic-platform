# InnerOS — cuatro carriles permanentes

**Versión:** 2026-12-27  
El carril es **propósito de la tarea**, no un servidor ni un agente exclusivo.

| Carril | Alcance | Ops de referencia (dic 2026) | Nodo habitual |
|--------|---------|------------------------------|---------------|
| **A** | MCP, Temporal, Mongo, Dev Swarm, continuidad, certificación, recovery, event bridge | `ops_444b08483101`, `ops_c8d7e44d0ef3`, `ops_3c5cf0199fcd`, `ops_9914b601d533` (no reactivar), `ops_d80de5d135b4`, `ops_23e50ec3d774` | Intel `.4` |
| **B** | CreatorCore, IS01, video, GPU, voz, YouTube | `ops_58f652f431de`, `ops_bbbd7645b5f1` | AMD `.5` (lease GPU) |
| **C** | Commerce, Stripe, tenants, Access One | PRs commerce, tenants YAML | Intel / CI; sin GPU |
| **D** | ERPNext, Contífico, InnerLedger, Proxmox, batch admin | `ops_bc3da7f6642e` | Intel `.4` hoy; workers futuros `.3` |

**Transversales:** Development Studio, artifact delivery, seguridad, backups, observabilidad — declarar carril primario + `capabilities: [...]` en payload.

**Memoria universal:** misma infra para A–D; ver [INNEROS_UNIVERSAL_MEMORY.md](INNEROS_UNIVERSAL_MEMORY.md). Studio: `dev_swarm_launch_task` crea **`ops_*`**; no hay segunda verdad `dev_*` en Mongo.

## Metadata opcional (sin migración masiva Mongo)

En `create_ops_task` / payload:

```json
{
  "execution_lane": "A",
  "lane_label": "coordination",
  "do_not_cross_lanes": ["B"]
}
```

Agentes deben rechazar trabajo fuera de carril salvo autorización explícita del owner en la misma `ops_`.

## Reglas de no solapamiento

- Video activo (carril B): no canary Qwen ni recover masivo en carril A sin cola.
- `ops_9914b601d533`: superseded por `ops_c8d7e44d0ef3`; excluir de fast lane y recover automático.
- ERP en `.4`: no cutover a `.3` sin plan reversible (carril D).
- Fast lane / AG-62_FAST_LANE: **no** certificación producto por defecto (ver Fase 2 en arranque).