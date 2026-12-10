# Commerce API — contrato para Codex / Web Studio (P0)

**Módulo:** `platform/inneros_commerce` · **Apps:** `inneros_commerce.staging_app:app` | `production_app:app`  
**Orden:** `ops_d1db387f8c4f` · **Catálogo:** `platform/inneros_commerce/data/catalog_approved.json` (238 SKU, no reimportar ZIP)

## Principios (Codex no implementa reglas comerciales)

- Precios, permisos y clasificación **solo** desde API (`permissions` por SKU).
- **No** campos de tarjeta en el frontend.
- Activación de servicios **solo** tras pago verificado (Stripe webhook firmado) o `POST /admin/orders/{id}/activate` por operador (pago coordinado ya confirmado).
- `tenant_id` público limitado a allowlist (`INNEROS_COMMERCE_PUBLIC_TENANTS`); pedidos devuelven `order_access_token` para consulta de estado.

## Autenticación

| Rol | Header | Uso |
|-----|--------|-----|
| Admin | `X-InnerOS-Commerce-Admin: <token>` | Catálogo completo, finanzas, emergency-stop, confirmación/activación |
| Ops worker | `X-InnerOS-Commerce-Ops: <token>` | Cola SMTP, procesar outbox |
| Comprador | `X-Commerce-Order-Token: <token>` | `GET /orders/{id}` (token devuelto en `POST /orders`) |

Env: `INNEROS_COMMERCE_ADMIN_TOKEN`, `INNEROS_COMMERCE_OPS_TOKEN`, `INNEROS_COMMERCE_ORDER_SECRET`.

## Endpoints públicos (storefront)

| Método | Ruta | Notas |
|--------|------|-------|
| GET | `/api/commerce/health` | Estado módulo |
| GET | `/api/commerce/payment-methods` | Stripe, Datafast (próximamente), transferencia coordinada |
| GET | `/api/commerce/catalog/{seller}` | `storefront=true` recomendado; `public_only` ignorado si no admin |
| GET | `/api/commerce/catalog/families/{seller}` | Agrupación Access One, Second Brain, etc. |
| POST | `/api/commerce/quotes` | QuoteOps / cotización (SKUs `quote_only`) |
| POST | `/api/commerce/orders` | Pedido por vendedor; `order_intent`: `checkout` \| `order` (pendiente pago) |
| POST | `/api/commerce/carts/checkout` | Carrito mixto → **una orden por vendedor** (LLC vs PC Doctor) |
| POST | `/api/commerce/stripe/checkout` | Solo LLC; `environment` `test` \| `live` según `permissions` |
| POST | `/api/commerce/stripe/payment-link` | Link compartible + cola email |
| GET | `/api/commerce/orders/{id}?tenant_id=` | Requiere `X-Commerce-Order-Token` |
| GET | `/api/commerce/quotes/{id}?tenant_id=` | Estado cotización |

## Payload catálogo (ejemplo)

```json
{
  "sku": "SKU-…",
  "title": "…",
  "unit_price": "49.00",
  "price_tbd": false,
  "currency": "USD",
  "commercial_status": "approved",
  "permissions": {
    "can_publish": true,
    "can_request_quote": false,
    "can_place_order": true,
    "can_checkout_test": true,
    "can_checkout_live": false
  }
}
```

Codex muestra botones según `permissions` únicamente.

## Flujos

### Pedido + Stripe (InnerChispa LLC)

1. `POST /orders` → `order_id`, `order_access_token`, `total`
2. `POST /stripe/checkout` o `payment-link`
3. Webhook `checkout.session.completed` → `paid` + fulfillment (si aplica módulo)
4. `GET /orders/{id}` con token → `fulfilled`

### Cotización sin precio público

1. `POST /quotes` → `reference_code` (ej. `ICQ-…`)
2. Email vía cola SMTP2GO (`POST /admin/email-outbox/process` worker)

### Carrito mixto

`POST /carts/checkout` con líneas de distintos `seller_entity` → `{ "orders": [ … ] }`.

### Pago coordinado (sin auto-activación)

1. `POST /orders` con `order_intent=order` → pendiente
2. Admin: `POST /admin/orders/{id}/confirm-payment` → `paid`, **sin** entitlement
3. Admin: `POST /admin/orders/{id}/activate` → fulfillment manual

## Ops / integraciones

| Método | Ruta | Auth |
|--------|------|------|
| GET | `/admin/payment-deliveries/pending` | Ops |
| POST | `/admin/email-outbox/process` | Ops (SMTP2GO) |
| POST | `/admin/emergency-stop` | Admin |
| POST | `/finance/quote` | Admin (margen, fees; no buyer) |
| GET | `/inventory-hint/{sku}` | Admin (Contífico bridge; sin inventar datos) |
| POST | `/stripe/webhook/{test\|live}` | Stripe signature |

## Proveedores

- **Stripe:** checkout + payment links (LLC).
- **Datafast / Payphone:** `disabled` / pending en `GET /payment-methods`.
- **SMTP2GO:** `SMTP2GO_API_KEY`, `SMTP2GO_SENDER`.

## Pruebas

```bash
cd innerops-agentic-platform/platform
PYTHONPATH=. pytest tests/test_commerce_secure_payment.py tests/test_commerce_api_http.py tests/test_commerce_security_rbac.py -q
```