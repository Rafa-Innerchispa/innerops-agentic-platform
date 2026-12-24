# Tiers de servicio (RAM ajustada hasta ampliación)

## P0 — Clientes y coordinación (siempre on)

- Mongo coordinación (Intel Docker; AMD réplica con cache acotado)
- `ralfia-mcp-profile@chatgpt_compact` (:8112)
- `ralfia-mcp-profile@ide_ops` (:8113)
- `ralfia-mcp.service` (:8102) si admin/voz/LAN lo requieren
- MCP router / oauth / ntfy / Temporal worker / ops remediation timers
- Home Assistant, energía/regletas (owner)

## P1 — Producción interna (on con balanceo)

- GitLab forge tick, fleet sync (diferido si swap > 85%)
- Dev Swarm / vLLM en **AMD** (no duplicar en Intel)
- Evolution / WhatsApp bridge

## P2 — Demos / hackathons / eval (off por defecto 24/7)

- Stack Docker `fm__l10n-ec-eval__*` (Frappe eval) — **~3 GiB+** en Intel
- ComfyUI en Intel (**~5 GiB**) — preferir AMD
- `ralfia-mcp-profile@quoteops` sin misión comercial activa
- Memory curator Notion hasta export válido (sin bucle 404)

## Acciones

```bash
# MCP: dejar compact + IDE; quoteops off
INNEROS_MCP_QUOTEOPS_ENABLED=0 bash platform/scripts/ensure_mcp_footprint_tiers.sh

# Hackathon/eval Docker idle (+ timer scan y ralf-hackathon-autopilot off)
bash platform/scripts/ops_tier2_hackathon_stack_idle.sh stop

# Balanceo (en self-heal timer)
# ops_node_load_balancer + defer fleet cuando swap lleno
```

**Nota P2 Intel (manual):** ComfyUI host (~5 GiB) y workers Frappe sueltos; parar ComfyUI solo cuando no haya generación activa (`INNEROS_COMFYUI_ON_INTEL=0` o stop del proceso en `~/apps/comfyui-venv`).