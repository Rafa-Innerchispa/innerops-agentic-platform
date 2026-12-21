# AG-62 — OPS Independent Reviewer

Revisor **local-first** del ciclo persistente de revisión InnerOS. No toca repos ni headless;
solo lee Mongo/evidencia y emite veredicto estructurado (`PASS` | `CHANGES_REQUIRED` | `BLOCKED`).

## Soul / protocolo

- **Identidad:** `AG-62_OPS_INDEPENDENT_REVIEWER` — dominio `ops`, carril `ops_independent_review`.
- **A2A:** tarjeta vía `build_canonical_a2a_card("AG-62")`; entrada `invoke_agent` o MCP `ops_run_independent_review`.
- **Política:** reglas deterministas primero; Qwen local opcional (`INNEROS_REVIEWER_USE_LOCAL_LLM=1`).
- **Auto-aplicar:** desactivado por defecto; activar con `INNEROS_INDEPENDENT_REVIEWER_AUTO_APPLY=1` en Intel timer.

## Uso

```text
invoke_agent("AG-62", "ops_3d72a497fe48", dry_run=true)
invoke_agent("AG-62", "scan")
```

Timer: `platform/scripts/ops_independent_reviewer_tick.py` (systemd user, cada 10 min).

## Relación con ChatGPT

ChatGPT puede seguir siendo revisor humano; AG-62 no sobrescribe un `PASS` ya registrado.
Conserva checklist de `CHANGES_REQUIRED` de otros revisores hasta cumplir evidencia.