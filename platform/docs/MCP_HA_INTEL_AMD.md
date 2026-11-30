# MCP alta disponibilidad — Intel (.4) + AMD (.5)

## Contrato

- ChatGPT entra por `https://mcp.pcdoctor.ai/router/mcp` (gateway `:8250`).
- Si **un nodo compact** cae o devuelve OAuth/MCP 401, el router debe usar el **otro**.
- **Mongo es único** para coordinación/OAuth: primario en Intel; AMD **no** usa `127.0.0.1:27017` local para MCP.

## Mongo (obligatorio en AMD)

En `platform/.env` del nodo AMD:

```bash
MONGO_URI=mongodb://192.168.1.4:27017/
MONGO_URI_PRIMARY=mongodb://192.168.1.4:27017/
```

Aplicar con:

```bash
python3 scripts/patch_env_lan_peers.py /path/to/inneros/inneros_core/platform/.env
systemctl --user restart ralfia-mcp-profile@chatgpt_compact.service
```

Intel mantiene `127.0.0.1:27017` (Mongo escucha en `0.0.0.0:27017` en LAN).

## Router

- Perfil `chatgpt_compact`: backends `inneros_compact` (Intel `:8112`) y `inneros_compact_amd` (AMD).
- Failover en `initialize`, `tools/list`, `tools/call` ante HTTP 401/errores de backend (PR #306+).

## Comprobación rápida (sin ChatGPT)

```bash
curl -sf http://127.0.0.1:8250/health | jq '.primary_backend,.mode,.backends_healthy'
```

Con token OAuth válido (desde vault/mongo, no pegar en chat): `initialize` a `8112` en **ambos** nodos debe devolver **200**.

## Vultr (tercer anillo)

Ver `platform/docs/VULTR_BACKUP_NETWORK.md`. El gateway puede añadirse un backend `inneros_compact_vultr` cuando exista un compact autenticado en cloud con el **mismo** `MONGO_URI` hacia Intel (o réplica).