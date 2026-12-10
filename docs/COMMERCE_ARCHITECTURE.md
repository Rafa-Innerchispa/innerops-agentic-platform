# Commerce — qué corre dónde (no tumba InnerOS)

## Resumen

**Vender con un link de Stripe** puede hacerse *sin* InnerOS: Stripe Dashboard o Mercury → enlace → email/WhatsApp.

**La maquinaria en InnerOS** sirve cuando quieres: catálogo canónico (238 SKU), pedido trazable, Guardian, webhook → entitlement, cola de envío del link, y misma API para la web Codex.

El núcleo de coordinación InnerOS (**MCP 8102**, Temporal, Mongo, ops runners) **no importa** `inneros_commerce` al arrancar. Commerce es un **módulo opcional** + proceso aparte.

## Capas

| Capa | Proceso / ubicación | Si se cae… |
|------|---------------------|------------|
| MCP Small, ops, Temporal | `192.168.1.4` (habitual) | Agentes y órdenes ops; **no** afecta pagos |
| **Commerce API** | `uvicorn inneros_commerce.staging_app:app` (puerto elegido, ej. 8808) | Solo catálogo/checkout/links de **ese** servicio |
| SQLite commerce | Archivo local del proceso staging | Solo pedidos de staging |
| **Web comercial** | Hosting (innerchispa.us, Vultr, etc.) | Solo vitrina; puede usar solo links manuales |
| **Stripe** | SaaS | Cobro alojado; tarjeta no pasa por tu PHP/HTML |

## Dependencias del módulo `inneros_commerce`

- Python 3 + `platform/requirements.txt` (incluye `stripe`, FastAPI)
- Variables / Owner Vault: `STRIPE_SECRET_KEY_TEST`, `STRIPE_WEBHOOK_SECRET_TEST` (o live)
- Opcional: `INNEROS_COMMERCE_CATALOG_JSON`, `INNEROS_COMMERCE_LAB_DEMO=true` (solo tests)
- **No** requiere: Mongo, Temporal, Redis, ni que MCP esté arriba

## Flujos soportados

1. **Checkout redirect** — `POST /api/commerce/stripe/checkout` (comprador va a Stripe Checkout)
2. **Payment Link** — `POST /api/commerce/stripe/payment-link` (URL compartible; ideal cotización / WhatsApp)
3. **Webhook** — `POST /api/commerce/stripe/webhook/{test|live}` → fulfillment + entitlement una vez

## Datafast vs links

Datafast/homologación página segura es carril **PC Doctor / Ecuador**. InnerChispa LLC puede operar **Stripe Payment Link** sin esperar Datafast. La web “muy segura” sigue en roadmap Codex; el cobro no tiene por qué bloquearse en el formulario propio.

## Despliegue cloud + hosting + failover

Ver **`docs/COMMERCE_DEPLOY.md`**: vitrina estática en hosting, API en Vultr (Docker), segundo `apiBases` en `config.local.js` hacia AMD/Tailscale. El buyer paga en Stripe aunque el sitio estático falle si ya tiene el link.

## Anti-fraude (superficie mínima)

- Catálogo en prod: `checkout_enabled` off hasta owner
- Sin campos de tarjeta en tu sitio
- Payment Guardian + emergency stop en API
- Rate limits por email/IP en checkout
- Webhook firmado obligatorio para activar servicios