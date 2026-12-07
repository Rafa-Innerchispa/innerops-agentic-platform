# Importación catálogo comercial 2026-12 (238 SKU)

**Fuente ChatGPT:** `InnerOS_Revenue_Catalog_2026-12.zip` · SHA256 `94efd84682fd00afe942f43bb5aaa76f14237b536d2cfd6f5cb753cee058ed16`

## Colocar el archivo en el repo

```bash
cp /ruta/revenue_catalog/catalog_approved.json \
  platform/inneros_commerce/data/catalog_approved.json
```

Verificar:

```bash
cd platform
PYTHONPATH=. python -c "from inneros_commerce.catalog_loader import load_catalog_file; i,m=load_catalog_file(); print(len(i), m)"
# Esperado: 238 filas (cuando el archivo completo está presente)
```

El archivo completo está en el repo (importado desde el ZIP del owner, diciembre 2026). Si falta, el runtime usa **`catalog_approved_seed.json`** (8 SKU P0) con **checkout deshabilitado**.

## Reglas de runtime

- **`INNEROS_COMMERCE_LAB_DEMO=true`** — solo pytest/AMD lab: catálogo demo $590/$49 (nunca producción).
- **`INNEROS_COMMERCE_CATALOG_JSON`** — ruta alternativa al JSON.
- La API pública (`GET /api/commerce/catalog/...?public_only=true`) expone `checkout_enabled`, `commercial_status`, `price_tbd`.
- Cobro bloqueado si `checkout_enabled` es false o `price_tbd` (0 checkout en paquete inicial).

## Codex / Notion

- Notion DB13 = registro histórico; página canónica «Catálogo comercial canónico — 2026-12» = versión autorizada.
- La web **no** almacena precios; solo consume la API.

## Owner: habilitar checkout

Por SKU en JSON (o futuro UI admin): `checkout_enabled: true` solo tras aprobar precio + GOV + Stripe test.