# Commerce API — contrato para páginas comerciales (Codex / Web Studio)

**Módulo:** `platform/inneros_commerce` · **Staging app:** `inneros_commerce.staging_app:app`  
**Rama:** `cursor/secure-commerce-payment-guardian-70b2` · **OPS:** `ops_4828c5a160b5`

## Principios

- Precio y SKU **solo** desde backend (`GET /api/commerce/catalog/{seller_entity}` + `POST /orders`).
- **No** campos de tarjeta en el frontend; Stripe Checkout alojado.
- Confirmación de pago **solo** vía webhook firmado (redirect del navegador no activa servicios).
- Entidad vendedora inmutable por SKU: `ent_innerchispa` → Stripe test/live; `ent_pcdoctor` → pasarelas locales (placeholder deshabilitado).

## Endpoints

| Método | Ruta | Uso |
|--------|------|-----|
| GET | `/api/commerce/health` | `payments_enabled`, proveedores locales |
| GET | `/api/commerce/catalog/{seller_entity}` | Catálogo autorizado (`ent_innerchispa`, `ent_pcdoctor`) |
| POST | `/api/commerce/orders` | Crea pedido; body `seller_entity`, `tenant_id`, `lines[]`, `buyer_email`, `terms_version`; opcional `client_total` (tamper → 403) |
| POST | `/api/commerce/stripe/checkout` | Sesión Checkout; `environment`: `test` \| `live`, `idempotency_key` obligatorio |
| POST | `/api/commerce/stripe/payment-link` | URL compartible (cotización/WhatsApp); encola envío email en outbox |
| GET | `/api/commerce/admin/payment-deliveries/pending` | Cola `pending` para worker SMTP2GO (staging) |
| POST | `/api/commerce/stripe/webhook/{environment}` | Stripe → plataforma (raw body + `Stripe-Signature`) |
| GET | `/api/commerce/orders/{order_id}?tenant_id=` | Estado reconciliación |
| GET | `/api/commerce/entitlements?tenant_id=` | Entitlements tras fulfillment |
| POST | `/api/commerce/finance/quote` | Simulación Dinero (Decimal, sin cobro) |
| POST | `/api/commerce/admin/emergency-stop?enabled=` | Kill switch pagos |

## Flujo Stripe sandbox (test)

1. `POST /orders` → `order_id`, `total` USD desde servidor.
2. `POST /stripe/checkout` → `checkout_url`, `payment_id`, `checkout_session_id`.
3. Redirigir comprador a `checkout_url` (Stripe test cards).
4. Webhook `checkout.session.completed` → fulfillment único + entitlement.
5. `GET /orders/{id}` → `status: fulfilled`.

## Credenciales

- **Credential Broker / Owner Vault:** categoría `stripe`, claves `STRIPE_SECRET_KEY_TEST`, `STRIPE_WEBHOOK_SECRET_TEST` (env fallback en lab).
- **E2E real Stripe:** BLOQUEADO sin secretos en VM; usar tests con `FakeStripeTransport` o staging autorizado.

## Ejecutar staging local

```bash
cd innerops-agentic-platform
pip install -r platform/requirements.txt
# layout CI evita shadowing stdlib `platform`:
GATE_ROOT=/tmp/inneros-commerce-staging
mkdir -p "$GATE_ROOT/platform/tests" && ln -s "$(pwd)/platform/inneros_commerce" "$GATE_ROOT/platform/inneros_commerce"
PYTHONPATH="$(pwd)/platform" uvicorn inneros_commerce.staging_app:app --host 127.0.0.1 --port 8190
```

## Pruebas

```bash
# Misma técnica que inneros-runtime-gates.yml (copiar tests, symlink siblings)
PYTHONPATH=.../platform pytest test_commerce_secure_payment.py test_commerce_api_http.py -q
```

Estado componentes: ver `docs/OPS_RESULT_ops_4828c5a160b5.md`.