# ChatGPT — catálogo gobernado (Access One, Device Fabric, Second Brain)

**OPS:** `ops_c8e634c68282` · **Owner gateway:** RAFAEL · **Fecha:** 2026-01-01

## Principios

1. **Un solo gateway público** — `https://mcp.pcdoctor.ai/router/mcp` (Intel `:8112` + failover AMD). Continuidad cloud en **Vultr** vía `https://mcp-cloud.pcdoctor.ai/mcp` (atlas `45.32.171.62`); **no** se despliega otro gateway.
2. **Perfil ChatGPT fijo** — `chatgpt_compact` mantiene **25 tools**; productos extra entran por **`capability_invoke`** o `route_mcp_tools`.
3. **Access One sin interferencia IDE** — capacidades de buildings son **solo lectura**; no sustituyen `cursor_claim_ops_task` ni sesiones OPS abiertas.
4. **Ejecución local primero** — sin inferencia Vultr/OpenAI automática desde este catálogo.

## Conexión (una vez)

| Campo | Valor |
|-------|--------|
| URL | `https://mcp.pcdoctor.ai/router/mcp` |
| OAuth | flujo MCP Small (`ralfia:read` + scopes memoria para Second Brain) |
| Perfil efectivo | `chatgpt_compact` |

## Descubrimiento

```text
capability_search(query="access one")
capability_invoke capability_id=governed.catalog.products.v1 parameters={}
```

## Access One

```text
capability_invoke buildings.access_one.launch.v1 parameters={"tenant_id":"baires"}
```

Devuelve `module_id`, `route_name`, `storage_namespace`, repo `inneros-buildings-access-one`.

## Device Fabric (AG-60)

En compact: `device_fabric_health`, `device_fabric_get`.

Ampliar inventario:

```text
route_mcp_tools(requested_profile="device_fabric_read", title="inventario bellini")
capability_invoke device.fabric.catalog.v1 parameters={"client_id":"bellini"}
```

Política: `MUTATION_POLICY.mode = read_only` en el fabric.

## Second Brain (contrato extensible)

```text
capability_invoke memory.second_brain.contract.v1 parameters={}
capability_invoke memory.second_brain.status.v1 parameters={"live": false}
```

Capacidades **reservadas** (implementación posterior, mismos manifests):

- `memory.second_brain.search.v1`
- `memory.second_brain.remember.v1`
- `memory.second_brain.graph.v1`

## Certificación local

```bash
cd platform
python3 scripts/certify_chatgpt_governed_catalog.py
```

## Referencias

- `platform/docs/MCP_HA_INTEL_AMD.md`
- `platform/docs/VULTR_BACKUP_NETWORK.md`
- `docs/CHATGPT_OPS_TASK_DISPATCH_20261125.md`