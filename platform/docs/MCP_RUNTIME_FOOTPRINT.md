# MCP en Intel — por qué hay varios procesos y cuál importa

## No confundir “700 tools” con “25 tools”

| Puerto | Unit | Qué ve el cliente | Proceso Python |
|--------|------|-------------------|----------------|
| **8102** | `ralfia-mcp.service` | Catálogo **completo** (`tools/list` grande) — admin / voz / LAN | **Mismo** `run_mcp_runtime.py` (carga todo `mcp_server`) |
| **8112** | `ralfia-mcp-profile@chatgpt_compact` | **25 tools** publicadas (router ChatGPT / `mcp.pcdoctor.ai`) | **Mismo** launcher, perfil `chatgpt_compact` |
| **8113** | `ralfia-mcp-profile@ide_ops` | ~32 tools IDE (Cursor, Codex, claim OPS) | Idem |
| **8110** | `ralfia-mcp-profile@quoteops` | Cotizaciones | Idem |

El router (`services/mcp-router-gateway/profiles.json`) envía ChatGPT a **8112**, no a 8102.

**Importante:** aunque ChatGPT solo ve 25 tools, **cada proceso carga el stack completo del servidor MCP en RAM**. Por eso un perfil “pequeño” puede inflarse a **~2 GiB** con el tiempo (fuga/retención); no es que esté sirviendo 700 tools a ChatGPT.

## Qué mantener con RAM ajustada

| Prioridad | Servicio | Motivo |
|-----------|----------|--------|
| **P0** | `ralfia-mcp-profile@chatgpt_compact` (8112) | Clientes ChatGPT / connector |
| **P0** | `ralfia-mcp-profile@ide_ops` (8113) | Cursor/Codex/continuidad IDE |
| **P1** | `ralfia-mcp.service` (8102) | Solo si usas admin, voz local, o herramientas fuera del perfil |
| **P2** | `ralfia-mcp-profile@quoteops` (8110) | Solo con misiones comerciales activas |

## Balanceo automático

- `ops_node_load_balancer` + self-heal: reinicia perfiles MCP si RSS > 1,2 GiB; no hace fleet sync con swap > 85%.
- Script: `bash platform/scripts/ensure_mcp_footprint_tiers.sh` (quoteops off por defecto).

## Mitigación sin quitar ChatGPT

No hace falta apagar el MCP compacto; hace falta **no tener 4 gigantes eternos** sin reciclar y **apagar quoteops** cuando no cotiza.