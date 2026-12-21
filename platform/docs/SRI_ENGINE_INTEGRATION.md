# InnerOS SRI engine integration and Contifico coexistence

## Purpose

InnerOS now has two complementary fiscal backends:

| Backend | Use today | Future use |
| --- | --- | --- |
| **Contifico** | Historical import, existing COT/FAC, customers, products, bank mirror, coexistence for new customers | Optional legacy connector while a customer migrates |
| **InnerOS SRI engine** | XML preview, health, comprobante queries, future XAdES/SOAP emission | Full own facturación system |

The engine is the separate NestJS service in
`Rafa-Innerchispa/inneros-facturacion-sri`, currently deployed privately at:

`https://ralfi-cloud.pcdoctor.ai/facturacion/`

## New InnerOS module

`platform/inneros_core_runtime/sri_engine.py`

Responsibilities:

- JWT login against the engine, with in-memory token cache.
- Credentials from environment or `owner_vault:sri_engine`.
- Public `/status`.
- Authenticated XML preview (`/sri/preview/factura`).
- Comprobante list/detail/XML.
- Fail-closed FAC bridge.

It intentionally does **not** duplicate XML generation, XAdES-BES signing or
SOAP SRI logic; those remain in the specialized engine.

## Capability gateway

Registered in `capability_gateway_sri_engine.py`:

| Capability | Mode | Risk |
| --- | --- | --- |
| `sri.engine.status.v1` | read-only | low |
| `sri.engine.preview.v1` | read-only | low |
| `sri.engine.comprobantes.list.v1` | read-only | low |
| `sri.engine.comprobante.get.v1` | read-only | low |
| `sri.engine.comprobante.xml.v1` | read-only | low |
| `sri.engine.emit.v1` | mutation | high |

Agents can discover and invoke them through the normal InnerOS capability
router.

## AG-10 Fiscal Signer

AG-10 was previously only a Contifico status wrapper. It now:

1. Accepts a JSON factura payload and routes it to `sri_engine.preview_factura`.
2. Otherwise returns the combined status of:
   - Private InnerOS SRI engine.
   - Existing Contifico connection.

This keeps the old Contifico lane alive while making the own signer engine the
actual fiscal path.

## Configuration

```text
INNEROS_SRI_ENGINE_URL=https://ralfi-cloud.pcdoctor.ai/facturacion
INNEROS_SRI_ENGINE_EMAIL=
INNEROS_SRI_ENGINE_PASSWORD=
INNEROS_SRI_ENGINE_EMIT_ENABLED=0
INNEROS_BILLING_BACKEND=contifico
```

Preferred credential storage:

- Category: `sri_engine`
- Keys: `service_email`, `service_password`
- Storage: Owner Vault

Do not put credentials in Git, Notion, chat or public frontend code.

## Routing policy

`INNEROS_BILLING_BACKEND=contifico` remains the default until full accounting
parity is reached. At this stage it is a **configuration preference/status
only**, not a per-tenant router. Existing Contifico workflows still use
Contifico, and explicit `sri.engine.*` capabilities call the own engine.
Valid preference values:

- `contifico`
- `inneros_sri_engine`

Invalid values fail safely back to `contifico`.

For a customer that already has Contifico, the migration path is:

1. Keep Contifico as system of record.
2. Import customers/products/documents into InnerOS.
3. Generate InnerOS XML previews in parallel.
4. Validate totals, taxes and sequences against Contifico.
5. Only after accountant approval, switch emission to `inneros_sri_engine`.

## Fiscal emission gates

`sri.engine.emit.v1` is intentionally fail-closed. A real FAC requires:

1. `INNEROS_SRI_ENGINE_EMIT_ENABLED=1`.
2. Explicit `owner_approved=true`.
3. Non-empty `approved_by`.
4. Required `idempotency_key`.
5. Valid P12 certificate in the engine.
6. SRI test-environment validation.

Although the new engine service has an emission endpoint, it currently lacks a
database-backed idempotency/replay contract. The InnerOS adapter refuses to
forward FAC even when the local feature flag and approval fields are set; it
returns `sri_engine_idempotency_contract_not_supported`. Add server-side
idempotency with uniqueness and recovery semantics before enabling this bridge.
No FAC has been emitted by this integration.

## Current verification

- Module tests: 9/9 OK.
- Existing Contifico math suite: 4/4 OK.
- Private engine health: database, Redis and SRI test WSDL reachable.
- PC Doctor preview sequence: `001-002-000002395`.

## Remaining work

- Create a least-privilege engine service account and store it in Owner Vault.
- Import the remaining Contifico emission points and historical sequences.
- Add webhook reconciliation from the engine into `ralfia_ledger_documents`.
- Add bank reconciliation, purchases, inventory, journal entries and reports.
- Run one complete parallel fiscal period before replacing Contifico.
