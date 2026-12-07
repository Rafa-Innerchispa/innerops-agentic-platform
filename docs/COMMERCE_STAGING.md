# Commerce staging (SYNTHETIC / sandbox)

**Module:** `platform/inneros_commerce`  
**NOT_CERTIFIED** for production until Owner Vault + Stripe live credentials and Temporal gates.

## Run locally

```bash
cd platform
export STRIPE_TEST_SECRET_KEY=sk_test_...
export STRIPE_TEST_WEBHOOK_SECRET=whsec_...
# optional Owner Vault broker:
# export INNEROS_OWNER_VAULT_JSON=...
uvicorn inneros_commerce.staging_app:app --host 127.0.0.1 --port 8168
```

- Health: `GET http://127.0.0.1:8168/api/commerce/health`
- Catalog: `GET /api/commerce/catalog/innerchispa_llc`
- Orders / Stripe / webhooks: see `platform/inneros_commerce/api.py`

## HTTPS via Tailscale Serve (AMD example)

```bash
bash platform/scripts/tailscale_serve_commerce_staging.sh
```

## Post-payment entitlements

Fulfillment writes `commerce_entitlements` (SQLite) and attempts Mongo mirror `commerce_entitlements_ledger` when `raphiia_openai.mongo_store` is available.