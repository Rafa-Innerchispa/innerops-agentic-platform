# InnerChispa Commerce storefront

Premium static ES/EN frontend in the existing commerce folder. This change does
not implement or alter Commerce, Stripe, SMTP2GO, accounting, Docker or Access One.

## Source and public configuration

Based on Cursor's integrated `bec9e3cc6791209e34a79f3ad8d6c9252b102290`
(PR #365, including Antigravity infrastructure). Until #364/#365 merge, the
frontend PR targets `cursor/commerce-ops-motor-70b2` to keep its diff frontend-only.
Reconcile/retarget to main after those dependencies are merged; never deploy an
entire older main over the hosting.

`config.js` contains a single public API authority, an approved public tenant,
terms version and preview flags. No private address, admin credential, catalog
JSON, banking data, price formula or failover writer is exported. The local QA
server supplies its private upstream on the server only. Private `8449` was used
for writes; `8448` was not used for writes.

All five `permissions` flags are honored independently. No row without
`can_publish` is rendered. Quote-only rows show a proposal label instead of a
price, even if a historical amount is present in the payload. Order pricing and
totals come from the API. No prices are summed or calculated in JavaScript.
Live payments are not exposed; Stripe test links additionally require an
explicit private-preview setting, every order line's test permission, the
provider's test availability and the buyer's `order_access_token` header.

## Features

- Product discovery precedes configuration: eight visual product presentations,
  two complementary service categories, localized benefits and illustrative use
  cases. Legacy family links also open the explanation. `CONTENT.md` records
  verified sources, copy limits and ownership.
- Second Brain links to its existing published demonstration and request form;
  InnerOS, Academy and Local AI link to the existing explanatory pages. The
  existing Commerce Access One route now presents the product instead of
  immediately opening a configurator.
- Ten required portfolio families; category and need-based navigation.
- Search, seller/availability filters, progressive 24-card rendering, product
  scope, seller identification and up-to-four-product comparison.
- Access One, Second Brain, Connect, CreatorCore/Web Factory, Local AI and Academy
  configurators. Inputs describe needs; no fabricated quote is calculated.
- Mixed selections create separate requests by seller and quote/order intent.
  Each received reference is persisted in the current browser session before
  processing the next group. Orders remain pending payment. No activation is
  inferred from a redirect or a submitted order.
- Buyer tokens are session-only, never embedded in links or stored in the cart.
  Private API errors and upstream addresses are not displayed to customers.
- No automatic retry/failover of POSTs; uncertain results stop resubmission.
  Explicit client rejection allows correction without claiming acceptance.
- No claim of email delivery while backend confirmation is absent.
- Keyboard focus, semantic controls, native dialog focus management, reduced
  motion, pause control, responsive 390/768/1440 layouts, legal/contact links.

The interface is bilingual. Canonical SKU names and authoritative scope stay as
supplied by the API; `title_en` is used when available. Translated catalog scope
should be supplied and approved by the backend/catalog editor, not invented by
the storefront. Family assignment is a presentation fallback until canonical
family metadata is complete; it is not a pricing or entitlement rule.

## Deterministic build and tests

```bash
python build.py --export /path/to/commerce-storefront
npm ci
npx playwright install chromium
npm test
```

Export includes only HTML, config and assets, with a SHA-256 manifest. Tests,
private development overrides, build tools and package files are excluded.
The existing Antigravity exporter can still be used; compatibility config files
now contain comments only, so it cannot copy a private hostname accidentally.

`tests/` uses explicitly synthetic intercepted API fixtures, not production
catalog data. The suite proves frontend behavior and does not certify a real
payment or email delivery. Separate evidence records the real private staging
journey using backend demo SKUs: quote, LLC order, PC Doctor order, returned buyer
tokens, pending-payment states and rejection without a token. No payment was
attempted. An initial catalog/quote permission mismatch was reported; staging
later supplied explicit demo SKUs for the successful journey.

Visual assets are reused from the published InnerChispa/CreatorCore ecosystem:
spark, private-ai, applications, neural-brain and security-home. They are
conceptual illustrations, not photographs of customer installations. Manrope
and its OFL license are carried with the runtime assets. Local AMD Qwen was used
for a bounded copy review; suggestions were reviewed rather than auto-published.

## Publishing gate

Target: `public_html/innerchispa.us/commerce/`, not `public_html/commerce/`.
Coordinate Antigravity's SFTP publication and rollback with a verified prior
snapshot if the directory exists and a strict existing host key. Publish only
the exported allowlist; preserve all other pages, DNS, WAF and Baires.

At this delivery the public API was still the old quote-only profile, while
the integrated backend PRs were not merged. The safe public release can expose
the portfolio and verified contact links; real order/quote controls require
the released API's authoritative public permissions. Never export the staging
demo catalog, its synthetic prices or private addresses to make the storefront
look populated. Public sales readiness, email sender verification and catalog
activation are separate from frontend QA.

The public `contactOnly: true` configuration explicitly keeps all remote mutations
and order forms closed, including a stale cart. The private preview supplies its
own configuration with contact mode off. Remove that release gate only after
the integrated public API, policies and approved catalog selection are verified;
individual product activation then follows server permissions without HTML edits.

## Product and price administration: explicit outstanding dependency

There is **no verified price editor in the supplied UI/API contract**. The
existing admin routes handle operations, not catalog editing. No fake Save or
Activate controls are included. The canonical source remains the backend
catalog, maintained through its controlled technical workflow until an editor
is delivered. Cursor and Antigravity were asked for the existing panel/API and
the owner requested publication of all ten families with each SKU's scope
reviewed. This does not authorize all imported amounts or internal records.

The required protected editor should provide: search by SKU/family/seller;
approved names and scope ES/EN; billing cadence; price/currency and tax policy;
publication, quote, order, test and live switches as separate permissions;
preview; server-side validation; version conflict detection; actor/reason/time
audit; and rollback. It must not silently change seller or the Baires contract,
nor enable live payments by turning on publication. Once that API/editor updates
the catalog, this storefront reflects it without regenerating HTML prices.
