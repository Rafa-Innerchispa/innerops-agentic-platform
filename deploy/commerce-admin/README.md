# Commerce owner panel

Same-origin URL on the dedicated Commerce API: `/api/commerce/admin/panel/`.
The panel contains no embedded secret. Login exchanges the existing server admin
credential for a 30-minute Secure/HttpOnly/SameSite=Strict cookie limited to the
Commerce admin path. Mutation requires the exact configured origin and a CSRF
nonce. The cookie authorizes catalog operations only, not existing payment or
provisioning admin endpoints. All changes are reviewed before saving.

## Configuration

- `INNEROS_COMMERCE_MANAGED_STOREFRONT=true`: public catalog and new `storefront`
  requests use only explicitly saved owner offers. Unconfigured source rows
  remain unavailable. Source catalog files are never rewritten.
- `INNEROS_COMMERCE_ADMIN_ORIGIN=https://accessone.innerchispa.us` and a strong
  `INNEROS_COMMERCE_ADMIN_TOKEN` (32+ characters, stored on host/Owner Vault).
- Existing dedicated persistent Commerce database, independently of Access One
  or Baires. Never point this service at a customer operational database.
- `INNEROS_COMMERCE_OWNER_EMAIL=info@innerchispa.us` queues owner notifications
  when a storefront quote is submitted. SMTP credentials and a running worker
  are required for delivery. The inbox works even while delivery is pending.

`storefront_offers` stores revisions; `storefront_offer_audit` retains old/new
values and the reason. Compare-and-set revisions prevent silent concurrent edits.
Changes are applied only to new storefront requests. Other tenant prices,
existing order lines and subscriptions remain unchanged. Buyer API never returns
the internal source catalog or admin history.

The panel edits titles, price, scope, billing frequency, three brand channels,
publication, quotation, orders and separate Stripe test/live flags. Seller and
currency remain fixed to the SKU. Stripe is limited to InnerChispa LLC, positive
defined prices, stated scope and server credentials. The dedicated payment
switch controls new payments only. Every new offer initially remains a draft.

## Deliberate current limits

The inherited Stripe engine creates one-time Checkout Sessions. Monthly/annual
prices can be saved for quoting; Stripe flags are rejected for those offers
until subscription billing and renewal/cancellation handling are implemented.
This prevents representing a one-time charge as a subscription. No existing
Stripe subscription is edited or repriced here. No real charge is part of QA.

No Stripe credentials were found in the connected Owner Vault's `stripe`
category during implementation. Connecting the account, credentials and webhook
and completing a real sandbox test remain prerequisites for payment activation.

The storefront reads channel-filtered offers from the central API. The six brand
home entry links use `?brand=innerchispa|pcdoctor|creatorcore` with ES/EN paths.
Runtime assets use content hashes to invalidate the hosting's year-long cache.
