# InnerAuth — páginas legales en pcdoctor.ai

Las rutas viven en el servidor OAuth (InnerAuth):

| Ruta | Contenido |
|------|-----------|
| `/privacy` | Política de privacidad |
| `/terms` | Condiciones del servicio |
| `/help` | Ayuda OAuth / portal |

En **auth.pcdoctor.ai** funcionan en cuanto el auth_server incluye `register_legal_routes(app)` y se reinicia el servicio.

## Dominio raíz `pcdoctor.ai`

Los pies de página enlazan a `https://pcdoctor.ai/privacy` y similares. Elige una opción:

### Opción A — Cloudflare (aplicado)

Zona `pcdoctor.ai` — ruleset fase `http_request_dynamic_redirect` (entrypoint `ed19642559b94e2798cfde4b76c772e1`, nov 2026):

| Origen (apex) | Destino | Regla |
|---------------|---------|-------|
| `/privacy` | `https://auth.pcdoctor.ai/privacy` | 301 |
| `/terms` | `https://auth.pcdoctor.ai/terms` | 301 |
| `/help` | `https://auth.pcdoctor.ai/help` | 301 |

Verificación:

```bash
curl -sS -o /dev/null -w "%{http_code} %{redirect_url}\n" https://pcdoctor.ai/privacy
# 301 https://auth.pcdoctor.ai/privacy
```

### Opción B — Nginx en el origen del apex

```nginx
location = /privacy { return 301 https://auth.pcdoctor.ai/privacy; }
location = /terms   { return 301 https://auth.pcdoctor.ai/terms; }
location = /help    { return 301 https://auth.pcdoctor.ai/help; }
```

### Opción C — HTML estático en el apex

Copia los archivos generados o sirve desde el repo:

`platform/raphiia_openai/static/legal/*.html`

Sube al bucket/origen del sitio principal si no quieres depender del subdominio auth.

## Verificación

```bash
curl -sS -o /dev/null -w "%{http_code}\n" https://auth.pcdoctor.ai/privacy
curl -sS -o /dev/null -w "%{http_code}\n" https://auth.pcdoctor.ai/terms
curl -sS -o /dev/null -w "%{http_code}\n" https://auth.pcdoctor.ai/help
```

Esperado: `200` y HTML con el logo `/static/branding/innerauth-logo.png`.