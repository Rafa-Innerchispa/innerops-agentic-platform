# InnerOS coordinación — automatización OPS (handoff 2026-12-21)

Lectura obligatoria antes de nuevas OPS de coordinación. Continuidad vía Mongo (Intel), no chat.

## Fuentes canónicas

1. `get_coordination_live()` — estado vivo (leases, OPS abiertas).
2. Dossier Mongo `inneros-coordination` (`project.handoff.get.v1` / `project.dossier.upsert.v1`).
3. Handoff durable `msg_af28cb8d9492d474` → `ralfia_agent_messages`.
4. Este documento y `docs/CC21_CREATORCORE_COORDINATION_FINDINGS_20261221.md`.

## Supervisor Intel (memoria + revisión)

| Capability | Alias histórico | Rol |
|------------|---------------|-----|
| `ops.supervisor.memory.get.v1` | — | Paquete compacto por proyecto/OPS/attempt |
| `ops.supervisor.memory.upsert.v1` | — | CAS incremental (SHA, tests, pending, decisiones) |
| `ops.review.run_independent.v1` | `ops_run_independent_review` | AG-61 + AG-62 advisory |
| `ops.review.submit_verdict.v1` | `ops_submit_review_verdict` | Veredicto advisory (no cierra OPS) |
| `ops.review.reopen.v1` | — | `REVIEW_REOPENED` con historial inmutable |

Colecciones Mongo: `inneros_ops_supervisor_memory`, `inneros_ops_review_certification_history`.

AG-61 = reglas deterministas (`ops_global_completion_gate`). AG-62 = rúbrica advisory (independiente del executor; cierre humano obligatorio).

## Gateway compacto (ChatGPT móvil)

Perfil `chatgpt_compact` sigue en **25 herramientas**; las operaciones anteriores se invocan con `capability_invoke`, no como MCP tools adicionales.

## Ejecutado en Intel (2026-12-21, owner autorizó “ejecutar todo”)

- **GitHub `main`:** `22474899` (coordinación completa + fix RACB `failed→verification`).
- **Runtime:** `~/inneros/inneros_core/platform` sincronizado; **Temporal worker** reiniciado.
- **Timers activos:** `inneros-ops-remediation`, `inneros-ops-remediation-drainer`, `inneros-ops-independent-reviewer`, `inneros-protected-power-circuits`.
- **Ciclo:** `inneros_coordination_cycle.py` + drainer AG-61 + tick AG-62.
- **OPS coordinación cerradas:** `ops_3d72a497fe48`, `ops_bdac6c9876f4`, `ops_401ee72cac99` → `COMPLETED_VERIFIED`.

## Restricciones

- `local_first`; sin gasto API externo sin `external_api_spend_authorized`.
- Sin secretos ni transcripciones completas en memoria supervisor.
- No marcar `completed` por existencia de commit solo.