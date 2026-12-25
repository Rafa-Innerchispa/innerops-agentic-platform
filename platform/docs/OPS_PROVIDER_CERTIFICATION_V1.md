# Certificación unificada Cursor / Codex / Antigravity (v1)

**Barra Cursor-parity** = misma evidencia fehaciente para los tres proveedores interactivos, sin depender del chat.

## Fases (0 créditos LLM por defecto)

| Fase | Qué prueba | Script |
|------|------------|--------|
| A | Read-only × N por proveedor (`git rev-parse`, claim + complete) | `ops_provider_readonly_canary_batch.py` |
| B | Bounded sintético (marker `docs/*_CANARY.md` + unittest receipt) | `ops_provider_bounded_canary.py --mode inline` |
| C | Fleet Intel × proveedor (routing + bounded direct) | `inneros_fleet_canary_matrix.py --single intel <prov>` |

Orquestador: `ops_provider_certification_suite.py` (escribe `var/evidence/ops_provider_certification_*.json` y `docs/OPS_PROVIDER_CERTIFICATION_LATEST.json`).

## Fase opcional (créditos mínimos)

| Fase | Qué prueba | Script |
|------|------------|--------|
| D | Una línea LLM en marker con pin economy | `ops_minimal_paid_canary.py` + `--with-llm` en el suite |

## Ejecutar en Intel (runtime con Mongo)

```bash
cd /home/rlopez/inneros/inneros_core/platform
export PYTHONPATH=.
export NOTIFY_OPS_CREATE_AUTHORIZATION=0 NOTIFY_OPS_TASKS=0
export INNEROS_OPS_SYNTHETIC_CANARY_AUTH=1
./venv/bin/python3 scripts/ops_provider_certification_suite.py \
  --providers cursor,codex,antigravity \
  --readonly-count 10
```

Solo plan (sin Mongo):

```bash
./venv/bin/python3 scripts/ops_provider_certification_suite.py --dry-run
```

## Criterio `certified: true`

- `readonly_batch`: `pass_count == providers × readonly-count`
- `bounded_inline`: los tres `ok`
- `fleet_intel_matrix`: cada fila Intel `ok`
- Con `--with-llm`: Codex/Antigravity `final_status` completed (o verification con usage)

Tras `git push` a `main`, promover runtime: `scripts/sync_platform_fleet_from_main.sh` (Intel + rsync AMD).

## Quién consume esto

- **Agentes / runbooks**: leen `OPS_PROVIDER_CERTIFICATION_LATEST.json` o evidencia en `var/evidence/`.
- **Owner**: un solo comando en Intel confirma los tres carriles antes de mandar OPS de producto.
- **Notion**: no es fuente de verdad; solo espejo manual si se desea.