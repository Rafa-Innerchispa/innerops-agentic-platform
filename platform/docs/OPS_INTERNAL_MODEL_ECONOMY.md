# Modelos OPS internos (económicos)

## Cómo se elige el modelo

1. **Por tarea:** `preferred_model` / `effective_model` en la OPS (vía `create_ops_task` o Mongo).
2. **Por complejidad (sin nombrar modelo):** `payload.model_tier` = `economy` | `standard` | `frontier` | `local` → `ops_model_tier.resolve_tier_model` (override env `INNEROS_CODEX_STANDARD_MODEL`, `INNEROS_CODEX_FRONTIER_MODEL`, etc.).
3. **Por proveedor (env):** `{PROVIDER}_OPS_PINNED_MODEL` — p. ej. `CODEX_OPS_PINNED_MODEL`, `ANTIGRAVITY_OPS_PINNED_MODEL`.
4. **Resolución:** `ops_dispatch_policy.resolve_preferred_model` → `local_first` fuerza local; si hay `preferred_model` gana; si hay `model_tier` sin pin explícito; si no, pin del proveedor.
5. **Validación en claim:** el modelo de la fila debe coincidir con el pin activo (`model_not_pinned` si no).

| Tier | Codex (default) | Antigravity | Cursor |
|------|-----------------|-------------|--------|
| economy | gpt-4.1-mini | gemini-2.5-flash-lite | composer-2.5-fast |
| standard | gpt-4.1 | gemini-3.8-flash-medium | composer-2.5 |
| frontier | gpt-6.2-sol | gemini-3.8-flash-medium | composer-2.5 |
| local | local-first-handoff | — | — |

## Tier económico recomendado (canarios / OPS internas)

| Proveedor | Variable economy | Default economy | Default código si no hay env |
|-----------|------------------|-----------------|------------------------------|
| Codex | `INNEROS_CODEX_ECONOMY_MODEL` | `gpt-4.1-mini` | `gpt-5.6-terra` (más caro) |
| Antigravity | `INNEROS_ANTIGRAVITY_ECONOMY_MODEL` | `gemini-2.5-flash-lite` | `gemini-3.8-flash-medium` |
| Cursor | — | `composer-2.5-fast` | igual |

Informe sin tocar Mongo:

```bash
PYTHONPATH=. ./venv/bin/python3 scripts/ops_internal_model_economy_report.py
```

## Canarios

| Tipo | Créditos | Script |
|------|----------|--------|
| Read-only (`git rev-parse`) | **0** | `ops_provider_readonly_canary_batch.py` |
| Bounded marker + unittest | **0** (sin `ALLOW_MODEL_EXEC`) | `ops_provider_bounded_canary.py --mode inline` |
| LLM mínimo (1 línea en `*_CANARY.md`) | **muy bajo** | `ops_minimal_paid_canary.py` + pin economy |

```bash
CODEX_OPS_PINNED_MODEL=gpt-4.1-mini \
INNEROS_CODEX_OPS_ALLOW_MODEL_EXEC=1 \
PYTHONPATH=. ./venv/bin/python3 scripts/ops_minimal_paid_canary.py --providers codex
```

Precios de referencia (OpenAI Responses): `openai_responses_provider._MODEL_PRICING_PER_1M` — comparar mini/lite vs terra/sol antes de cambiar defaults globales.

## Guardas de crédito / slots headless

Ver **`OPS_PROVIDER_CREDIT_GUARDS.md`** (límites diarios, exención de canarios, anti-ráfaga por `from_agent`).