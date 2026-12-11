# InnerChispa Commerce

Shared ES/EN storefront with eight product presentations and two complementary
service categories. Product value comes before configuration and purchasing.
`CONTENT.md` records editorial sources. Existing Second Brain, InnerOS, Academy
and Local AI pages are reused through links to their published material.

## Central administration

The protected owner panel is served by the dedicated Commerce API at
`/api/commerce/admin/panel/`. See `../commerce-admin/README.md` for authentication,
price revisions, brand channels, owner inbox and deployment requirements.
The current branch integrates main including backend/infra PR364/365/366 and
supersedes the standalone frontend PR367. Publish scoped bundles, never an old
main checkout over the live sites.

Public runtime configuration contains no admin credential or private address.
`contactOnly:false` allows the storefront to read the managed catalog; this does
not approve any offer or enable payments. With server-side
`INNEROS_COMMERCE_MANAGED_STOREFRONT=true`, unconfigured offers are unavailable.
Source catalog prices are not automatically activated. Price and availability
updates come from the API without rebuilding HTML.

Publish, quote, order, Stripe test and Stripe live permissions are independent.
No client price calculations or admin tokens are sent with buyer requests.
Each seller/intention produces its own request; buyer order tokens remain in
session storage and are sent by header. The Stripe Checkout action additionally
requires the server payment switch, credentials and per-line permission.
Live or test return pages never imply payment confirmation.

The current payment engine supports one-time charges. Monthly/annual offers may
be prepared for quotation, but their Stripe flags are rejected until recurring
billing is implemented. Baires prices and operational deployments are separate;
existing order snapshots and subscriptions are not repriced.

## Publication and verification

Run `python build.py --export <output>` for the public-only bundle (the manifest records its current file count).
Content hashes on CSS/JS/config URLs prevent the hosting's year-long asset cache
from retaining older versions. Tests, internal catalog JSON and local configs
are excluded. The owner panel is published only with the API, outside this bundle.

`link_brand_homes.py <downloaded-source> <output>` inserts Products links into
six existing home files byte-for-byte except the added primary-nav links. Verify
current source hashes and keep backups before uploading those exact files.

Run `npm ci`, `npx playwright install chromium`, then `npm test`. QA uses explicit
synthetic contract fixtures and does not create real orders. Configure
`PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` or `PLAYWRIGHT_MODULE` only for an existing
local browser installation. Real cloud/browser and publication receipts are
recorded separately from synthetic tests.

## Product inquiries without prices or Stripe

`assets/inquiry.js` mounts a short quote-request form on each product explanation
and an orientation form in the catalog. Product type, definition and contextual
examples come from `COMMERCE_PLAIN` in `assets/products.js`. Requests post to
`/api/commerce/inquiries`, require explicit contact consent, validate the product
and brand, and receive a public reference only after server storage succeeds.
Retries with the same payload retain a UUID; the server returns the same receipt
and rejects a different payload reusing that UUID. Customer input stays in the
page on failure; it is not stored in browser storage. In contact-only mode, the
form is replaced by a clearly labeled email link.

Requests are independent of SKU quote/order permissions and never create orders,
payments, entitlements or customer-tenant records. The additive
`storefront_inquiries` table belongs to the dedicated Commerce database. The
protected owner inbox includes these requests. There is no public read endpoint
for personal details, and automatic email delivery is not claimed. Existing
write guards, strict per-IP throttling and CORS apply; the endpoint additionally
requires an allowed Origin. Keep Stripe disabled and Baires unchanged.
