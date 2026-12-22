# Checkpoint — Remediation v2 (event queue + AG-61) — 2026-12-20

## Qué se añadió (sin quitar comportamiento previo)

- Campos **opcionales** en Mongo: `remediation_due_at`, `remediation_reason`, `remediation_journal`, `remediation_attempts`.
- Hooks **solo encolan** remediación; no cambian `status`/`claim` salvo acciones AG-61 ya existentes.
- **Drainer** ~45s (`inneros-ops-remediation-drainer.timer`) — sale en <1s si cola vacía.
- **Safety net** 15 min (`inneros-ops-remediation.timer`) — hygiene + barrido legacy.
- Temporal: reintentos de gate (12/22/35s) en errores recuperables + `activity_schedule_ops_remediation`.

## Rollback rápido (Intel)

```bash
systemctl --user disable --now inneros-ops-remediation-drainer.timer
export INNEROS_REMEDIATION_EVENTS=0   # en platform/.env
systemctl --user restart inneros-coordination-cycle.timer  # opcional
```

Los timers antiguos (autopilot 2 min, coordination 5 min) **no se modifican** salvo que el cycle llame al drainer (ligero).

## Worker Temporal

Tras desplegar `temporal_workflows.py` / nuevas activities, reiniciar workers user:

```bash
systemctl --user restart inneros-temporal-worker.service   # si existe unidad consolidada
# o el servicio que cargue inneros_core_runtime.temporal_worker
```

## Verificación

```bash
cd ~/inneros/inneros_core/platform
PYTHONPATH=. ./venv/bin/python3 scripts/ops_remediation_drainer.py
systemctl --user list-timers '*remediation*'
```

## Evidencia

`platform/var/evidence/ops_remediation_*.json` y state key `ops_remediation_agent:<hostname>`.