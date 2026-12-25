# Guardas de crédito y ejecución (Cursor / Codex / Antigravity)

## Dos capas (no confundir)

| Capa | Qué limita | Dónde |
|------|------------|--------|
| **Slots headless por proveedor** | Cuántas ejecuciones headless “de producto” al día/mes | `execution_resource_guard` + `external_repair_agent._credit_config` |
| **Gasto API por token** | USD / llamadas OpenAI, Nebius, etc. | `paid_api_guard.py` |
| **Por tarea** | Reintentos, segundos, llamadas modelo | `MAX_EXECUTIONS=3`, `MAX_MODEL_CALLS=12`, `MAX_TASK_SECONDS=1800` + `payload.budget_estimate` + `headless_dispatch_attempts` |

## Límites diarios por defecto (producto)

Tras 2025-12-25: **Codex/Cursor 12/día** (antes 3/5), Antigravity 50. Mensual Codex/Cursor 60.

Override sin tocar Mongo:

```bash
export INNEROS_OPS_DAILY_LIMIT_CODEX=20
export INNEROS_OPS_MONTHLY_LIMIT_CODEX=80
```

Persistencia opcional en Mongo: clave de coordinación `external_repair_credit_governor`.

## Lo que **no** consume slots diarios

- Canarios sintéticos (`synthetic_canary`, `INNEROS_OPS_SYNTHETIC_CANARY_AUTH`, fleet matrix).
- `ops_minimal_paid_canary` (cert LLM mínimo autorizado).
- Tareas `task_class=canary` / `execution_lane=canary` para ráfaga (solo la admisión anti-loop usa `from_agent`).

## Anti tareas repetitivas (sin quemar créditos)

Variables:

- `INNEROS_OPS_BURST_WINDOW_MINUTES` (default **90**)
- `INNEROS_OPS_BURST_MAX_HEADLESS_PER_AGENT` (default **8**)

Si el mismo `from_agent` (p. ej. `inneros_fleet_canary_matrix`, `ops_matrix_40_*`) deja más de N tareas **no terminales** recientes para un proveedor → `resource_provider_burst_from_agent`.

**Regla práctica:** certificación = scripts con exempt; **no** lanzar matrix 40 en bucle contra Codex con LLM.

## Ver estado en Intel

```bash
PYTHONPATH=. ./venv/bin/python3 -c "
from inneros_core_runtime.external_repair_agent import external_credit_status
import json
print(json.dumps(external_credit_status('codex'), indent=2))
"
```

Contadores de reserva del guard: documentos Mongo `ralfia_coordination_state` con `_id` `execution_resource_guard:codex:daily:YYYY-MM-DD`.

## Desbloquear tras cert masiva

1. Subir límites (env o defaults nuevos) y redeploy runtime.
2. Los canarios cert **no** deberían rellenar el contador de producto.
3. Si un contador quedó alto por OPS viejas etiquetadas como producto, esperar cambio de día UTC o ajustar reserva en coordinación (solo owner, con evidencia).