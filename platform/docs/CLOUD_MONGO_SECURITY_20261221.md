# Mongo y borde cloud — endurecimiento (dic 2026)

## Qué hace “endurecer Mongo”

No mueve la contabilidad ni cambia qué lee Access One. Solo controla **quién puede abrir el puerto 27017** hacia la base.

| Sitio | Rol Mongo | Acción aplicada |
|-------|-----------|-----------------|
| **Miami `inneros-cloud-core`** | **No hay** contenedor Mongo hoy; cloud-core usa SQLite + servicios en Docker con bind local (`127.0.0.1` / `172.18.0.1`). | **UFW:** `DENY 27017` (v4/v6). Reglas existentes de Access One / ingress Docker **intactas**. |
| **Intel `192.168.1.4`** | Mongo primario coordinación (`pcdoctor_swarm`). | Docker republicado: **`127.0.0.1:27017`** + **`192.168.1.4:27017`** (ya no `0.0.0.0`). Volumen `mongodb_data` sin tocar. |

## Estructura en repo (para repetir sin improvisar)

- Compose canónico: `platform/deploy/mongo/docker-compose.mongo-lan.yml`
- Aplicador idempotente: `platform/scripts/apply_mongo_bind_hardening.py`

```bash
# Intel (homelab primario)
INNEROS_MONGO_COMPOSE=/ruta/docker-compose.mongo-lan.yml \
  python3 platform/scripts/apply_mongo_bind_hardening.py intel

# Miami (solo reglas + barrido compose en /opt)
python3 platform/scripts/apply_mongo_bind_hardening.py vultr
```

## Verificación rápida

- Intel: `mongosh mongodb://127.0.0.1:27017/` → `ping`
- Intel: `ss -lntp | grep 27017` → solo `127.0.0.1` y `192.168.1.4`
- Miami: `ss -lntp | grep 27017` → vacío
- Miami: `https://accessone.innerchispa.us` → respuesta HTTP (302/200 según ruta)

## Política producto (sin cambio)

- **Miami:** Access One + `inneros-ralfi-cloud` + Contifico vía MCP (borde PSD).
- **Intel:** ledger/sync Contifico y OPS maestro.
- **Futuro:** si se añade Mongo en Vultr, usar **solo** `127.0.0.1:27017:27017` en compose; UFW ya niega 27017 desde Internet.

Evidencia aplicación: 2026-12-21 — `apply_mongo_bind_hardening.py` en Intel + Vultr; `local_ping: ping_ok` en Intel.

## Endurecimiento borde mercado (`apply_ecosystem_edge_hardening.py`)

### Miami (público) — aplicado

- **UFW:** entra solo **22, 80, 443, 7661**; **DENY** explícito a puertos de DB/admin (27017, 5432, 8168, 810x, 9000, etc.).
- **DOCKER-USER:** tráfico a contenedores desde Internet solo **80/443**; resto **DROP** (reglas comentadas `inneros-edge-hardening`).
- **Reinicios:** ninguno en Access One / Caddy / commerce; verificado **302** en access + commerce tras cambio.
- **Si reinicias el VM:** reglas iptables deben persistir (`iptables-persistent` en el host).

### Intel (casa) — aplicado sin sudo

- **Docker republicado** (recreación contenedor, ~1–2 min total): Portainer, Open WebUI, Whisper, n8n, Postgres, Qdrant, Evolution API, etc. Ya **no** en `0.0.0.0`; uso LAN vía **`192.168.1.4`** donde aplica.
- **Mongo** (paso anterior): `127.0.0.1` + `192.168.1.4`.

**Impacto que pudiste notar:**

| Servicio | Efecto |
|----------|--------|
| **Evolution / WhatsApp API** | ~30 s caída al recrear; reconexión automática si el stack está sano. |
| **n8n** | Reinicio contenedor; workflows en marcha se cortan y reanudan al subir. |
| **Postgres / Qdrant** | Segundos sin DB en host; agentes MCP en el mismo Intel reconectan. |
| **Portainer / Open WebUI** | Solo desde **localhost** o túnel; ya no desde “cualquier IP” en la LAN sin usar `192.168.1.4` en DBs. |
| **MCP 8100–8103** (procesos host, no Docker) | **Siguen en 0.0.0.0** hasta un paso con **sudo** (ver abajo). |

### Pendiente en Intel (una vez con `sudo` en el servidor)

```bash
sudo python3 platform/scripts/apply_ecosystem_edge_hardening.py intel
```

Eso habilita **UFW LAN-only** + **DOCKER-USER** (bloquea Internet directo a Docker/MCP aunque el router reenvíe puertos). **No** afecta Cloudflare/túneles salientes.