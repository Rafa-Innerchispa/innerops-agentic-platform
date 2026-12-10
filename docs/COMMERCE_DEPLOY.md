# Commerce — cloud + hosting + failover local

## Arquitectura

| Pieza | Dónde | Rol |
|-------|--------|-----|
| **Vitrina** | Hosting compartido (`innerchispa.us/commerce/`) | HTML/JS estático; sube carpeta `deploy/commerce-storefront/` |
| **API** | Vultr (Docker) o AMD (systemd) | Catálogo, pedidos, Payment Links, webhooks |
| **Cobro** | Stripe (hosted) | Tarjeta nunca en tu HTML |
| **Failover** | `config.local.js` | Lista `apiBases`: cloud primero, Tailscale local segundo |

InnerOS MCP / Temporal **no** forman parte de este stack.

## 1) API en Vultr (recomendado producción)

```bash
cd deploy/commerce-api
cp .env.example .env
# editar secretos Stripe y dominio
docker compose up -d --build
```

- Health: `https://commerce.innerchispa.us/api/commerce/health`
- Storefront opcional en el mismo host: `https://commerce.innerchispa.us/store/`

Poner **nginx/Caddy** delante con TLS y proxy a `:8168`. Webhook Stripe:

`POST https://commerce.innerchispa.us/api/commerce/stripe/webhook/test`

## 2) API local (AMD, plan B)

```bash
cd innerops-agentic-platform/platform
export INNEROS_COMMERCE_DB_PATH=/var/lib/inneros/commerce.db
export INNEROS_COMMERCE_PLANE=local
export INNEROS_COMMERCE_PUBLIC_BASE=https://YOUR-HOST.ts.net
export STRIPE_TEST_SECRET_KEY=sk_test_...
uvicorn inneros_commerce.production_app:app --host 0.0.0.0 --port 8168
```

Exponer con Tailscale Serve (`platform/scripts/tailscale_serve_commerce_staging.sh` adaptado al puerto 8168).

## 3) Subir vitrina al hosting

```bash
bash platform/scripts/export_commerce_storefront.sh
# sube dist/commerce-storefront/ a public_html/commerce/ (FTP/rsync)
```

En el hosting, crear `config.local.js` desde `config.local.js.example` con:

- `apiBases[0]` = URL cloud
- `apiBases[1]` = URL Tailscale AMD

Codex solo necesita enlazar desde la home: `/commerce/access-one.html` y `/commerce/catalog.html`.

## 4) Catálogo en la web

La vitrina llama:

`GET /api/commerce/catalog/ent_innerchispa?storefront=true`

Muestra todos los SKU no internos (aunque `publicar_web` siga en false). **Comprar** solo si `checkout_enabled` en el JSON; si no, **cotización**.

## 5) Enlace desde sitio principal

```html
<a href="/commerce/access-one.html">Access One</a>
<a href="/commerce/catalog.html">Servicios</a>
```

## 6) Checklist go-live

- [ ] DNS `commerce.` → Vultr
- [ ] TLS + webhook Stripe test
- [ ] Owner Vault o env con claves test
- [ ] Un SKU piloto con `checkout_test_enabled`
- [ ] `config.local.js` en hosting con failover