# Stripe payment receipt correction

The production Commerce API has later subscription and webhook work absent from
this branch. Do not deploy this whole branch over that runtime. Apply only the
additive patch to the preserved source hashes and include stripe_receipts.py.
The receipt renderer can be added to the actual hosting confirmation pages
without changing their existing navigation, newer JS, prices or payment flags.

The Stripe Checkout success URL must contain session_id={CHECKOUT_SESSION_ID}.
POST /api/commerce/stripe/receipt resolves the unguessable session ID against a
persisted Stripe payment. It is read-only and returns an allowlisted summary,
never customer email, tenant, token, internal costs or metadata. It does not
mark an order paid. Treat the session identifier as a limited receipt capability.
The HTML uses no-referrer and the response no-store. Unknown IDs fail closed.
Payment confirmation is different from service implementation/activation.

Tests: four backend receipt tests and ten ES/EN browser checks, including mobile
and desktop. Existing real sandbox order is paid, with a single payment,
transaction and fulfillment. Never create a second payment to fix the receipt.
Receipt display does not certify email delivery. Live payments stay disabled.
