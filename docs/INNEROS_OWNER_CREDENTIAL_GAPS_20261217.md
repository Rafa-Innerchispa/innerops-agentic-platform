# Gaps de credenciales / datos — solo Rafael (2026-12-17)

Estructura de código ya desplegada en Intel + AMD (worktree `platform-wt-local-zero`).  
Lo que falta es **configuración y datos de negocio**, no más scaffolding de agentes.

## AMD matrix (cierre técnico)

- Evidence: `ops_matrix_100x2_m100x2-amd-20261217-9da91b27.json`
- Internals 50: **passed=33, business_blocked=17, system_failed=0**
- Externals IDE (corrida previa con stamp canary): **50/50** tras honor pin en `stamp_coding_claim_routing`

Los 17 “fallos” internos son bloqueos lógicos reales (no cola/claim):

| Clase | Qué pide |
|---|---|
| `client_not_found` (quote/invoice/report) | Cliente CRM real (`client_*`) con datos fiscales |
| LinkedIn no listo | `LINKEDIN_ACCESS_TOKEN` + `LINKEDIN_AUTHOR_URN` en panel `:2002` |
| Guardian `health_ok=false` | Revisar servicios caídos en el nodo (operación, no código) |
| Peer ops `peer_degraded` | Snapshot peer Intel↔AMD degradado (red/servicio peer) |

## Publicaciones — AG-11 Media Marketing

| Canal | Estado código | Acción Rafael |
|---|---|---|
| LinkedIn | Cliente live (`linkedin_client`) | Token + author URN en panel |
| Instagram | Stub Graph API (`instagram_client`) | Meta app: `META_APP_ID`, `INSTAGRAM_BUSINESS_ACCOUNT_ID`, `INSTAGRAM_PAGE_ACCESS_TOKEN` |
| Facebook | Stub Graph API (`facebook_client`) | `FACEBOOK_PAGE_ID` + `FACEBOOK_PAGE_ACCESS_TOKEN` (+ Meta app) |
| X / TikTok | Estructura en `social_publish` | Apps developer + keys cuando se prioricen |

Runner AG-11 ahora: `draft/save` → `queue` → `approve` → `publish(channel, dry_run)` + `readiness`.

## Comercial — AG-16 / 38 / 46 (cotizar) + AG-17 / 48 (facturar)

| Pieza | Estado | Acción Rafael |
|---|---|---|
| Vero / quote stack | Código OK | Probar con `client_ref` real |
| Contífico | Bridge + AG-17; `emit_contifico_invoice` → `invoice_create` (ya no stub) | `CONTIFICO_WRITE_ENABLED=1` **y** `CONTIFICO_FISCAL_EMIT_ENABLED=1` + `approved_by` |
| Factura dry_run | Bloquea sin cliente | Alta CRM + RUC/cédula válido |
| `commercial_readiness` | Módulo nuevo | `invoke_agent AG-16/17 message=readiness` |
| AG-17/48 `FAC_EMIT_ENABLED` | Sigue `False` en agentes (seguro) | No flip hasta Contífico connected + persona enlazada |

## Alexa ↔ NTFY

Cola durable Mongo + worker `inneros-alexa-announce-queue` (ya enlazado a lifecycle/push).  
Si un anuncio no suena: revisar servicio user systemd en el nodo y HA `notify.echo_cuarto_speak`.

## Checklist corto owner

1. Panel `:2002` → LinkedIn token + URN  
2. Meta Business → IG/FB tokens (cuando toque publicar)  
3. CRM → 1 cliente de prueba con tax id  
4. Contífico → connected y política emit  
5. Guardian/peer → mirar servicios degradados (ops, no API keys)
