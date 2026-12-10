from __future__ import annotations

import hashlib
import threading
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from inneros_commerce.catalog import CatalogService
from inneros_commerce.credentials import CredentialBroker, EnvCredentialBroker
from inneros_commerce.models import (
    CartLine,
    GuardianDecision,
    OrderStatus,
    PaymentProvider,
    PaymentStatus,
    SellerEntity,
)
from inneros_commerce.payment_guardian import PaymentGuardian
from inneros_commerce.pricing import PricingEngine
from inneros_commerce.providers.local_disabled import DisabledLocalProviders
from inneros_commerce.providers.stripe_checkout import (
    CheckoutSessionRequest,
    StripeCheckoutProvider,
    payload_sha256,
)
from inneros_commerce.provisioning import provision_from_order
from inneros_commerce.store import CommerceStore
from inneros_commerce.money import d
from inneros_commerce.credentials import OwnerVaultCredentialBroker
from inneros_commerce.entitlements import persist_entitlement
from inneros_commerce.finance_engine import DATAFAST_UNKNOWN, FinanceEngine, STRIPE_US_CARD_DOMESTIC


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CommerceService:
    """Order → guardian → Stripe Checkout → webhook → single fulfillment."""

    def __init__(
        self,
        store: CommerceStore | None = None,
        catalog: CatalogService | None = None,
        broker: CredentialBroker | None = None,
        use_owner_vault: bool = True,
        stripe_provider: StripeCheckoutProvider | None = None,
        guardian: PaymentGuardian | None = None,
    ) -> None:
        self.store = store or CommerceStore()
        self.catalog = catalog or CatalogService()
        self.pricing = PricingEngine(self.catalog)
        if broker is not None:
            self.broker = broker
        elif use_owner_vault:
            self.broker = OwnerVaultCredentialBroker(EnvCredentialBroker())
        else:
            self.broker = EnvCredentialBroker()
        self.stripe = stripe_provider or StripeCheckoutProvider()
        self.guardian = guardian or PaymentGuardian(self.store)
        self.local_providers = DisabledLocalProviders()
        self.finance = FinanceEngine()
        self._fulfillment_lock = threading.Lock()
        for sku, qty in self.catalog.tracked_skus():
            if qty is not None:
                self.store.seed_catalog_inventory(sku, int(qty))

    def list_catalog(
        self,
        seller_entity: SellerEntity,
        *,
        public_offer: bool = True,
        storefront_browse: bool = False,
    ) -> list[dict[str, Any]]:
        rows = self.catalog.list_for_seller(
            seller_entity, public_offer=public_offer, storefront_browse=storefront_browse
        )
        return [
            {
                "sku": i.sku,
                "title": i.title,
                "unit_price": str(i.unit_price) if not i.price_tbd else None,
                "price_tbd": i.price_tbd,
                "currency": i.currency,
                "subscription_interval": i.subscription_interval,
                "billing_kind": i.billing_kind,
                "commercial_status": i.commercial_status.value,
                "checkout_enabled": i.checkout_enabled,
                "family": i.family,
                "related_sku": i.related_sku,
                "inventory": i.inventory,
            }
            for i in rows
        ]

    def create_order(
        self,
        *,
        seller_entity: SellerEntity,
        tenant_id: str,
        lines: list[dict[str, Any]],
        buyer_email: str,
        terms_version: str,
        client_ip: str,
        user_agent: str = "",
        client_total: Decimal | None = None,
    ) -> dict[str, Any]:
        cart = [CartLine(sku=str(x["sku"]), quantity=int(x["quantity"])) for x in lines]
        quote = self.pricing.quote(seller_entity=seller_entity, tenant_id=tenant_id, lines=cart)
        tamper = False
        if client_total is not None and client_total != quote.total:
            tamper = True

        verdict = self.guardian.evaluate_checkout(
            quote=quote,
            buyer_email=buyer_email,
            client_ip=client_ip,
            tenant_id=tenant_id,
            user_agent=user_agent,
            price_tamper_detected=tamper,
        )
        if verdict.decision == GuardianDecision.DENY:
            return {"ok": False, "error": "guardian_denied", "verdict": verdict.__dict__}
        if verdict.decision == GuardianDecision.REVIEW_REQUIRED:
            return {"ok": False, "error": "guardian_review_required", "verdict": verdict.__dict__}

        order_id = self.store.new_order_id()
        now = _now()
        order_row = {
            "order_id": order_id,
            "tenant_id": tenant_id,
            "seller_entity": seller_entity.value,
            "currency": quote.currency,
            "subtotal": str(quote.subtotal),
            "tax": str(quote.tax),
            "total": str(quote.total),
            "lines": [line.__dict__ | {"unit_price": str(line.unit_price), "line_total": str(line.line_total)} for line in quote.lines],
            "status": OrderStatus.PENDING_PAYMENT.value,
            "terms_version": terms_version,
            "buyer_email": buyer_email.lower(),
            "created_at": now,
            "updated_at": now,
        }
        with self.store.transaction() as conn:
            for line in cart:
                if not self.store.reserve_inventory(conn, line.sku, line.quantity):
                    return {"ok": False, "error": "insufficient_inventory", "sku": line.sku}
            self.store.create_order(conn, order_row)
            self.store.record_terms(conn, order_id, terms_version, buyer_email)
        return {"ok": True, "order": self.store.get_order(order_id), "quote": quote}

    def start_stripe_checkout(
        self,
        *,
        order_id: str,
        tenant_id: str,
        environment: str,
        idempotency_key: str,
        success_url: str,
        cancel_url: str,
        client_ip: str,
    ) -> dict[str, Any]:
        if not self.store.payments_enabled():
            return {"ok": False, "error": "payments_suspended"}

        existing = self.store.get_payment_by_idempotency(idempotency_key)
        if existing:
            return {"ok": True, "payment": existing, "idempotent": True}

        order = self.store.get_order(order_id)
        if not order or order["tenant_id"] != tenant_id:
            return {"ok": False, "error": "order_not_found"}
        if order["status"] not in (OrderStatus.PENDING_PAYMENT.value, OrderStatus.DRAFT.value):
            return {"ok": False, "error": "order_not_payable"}
        if order["seller_entity"] != SellerEntity.INNERCHISPA_LLC.value:
            return {"ok": False, "error": "stripe_only_innerchispa_llc"}

        creds = self.broker.stripe_credentials(environment)
        if not creds:
            return {"ok": False, "error": "stripe_credentials_missing"}

        payment_id = self.store.new_payment_id()
        now = _now()
        payment_row = {
            "payment_id": payment_id,
            "order_id": order_id,
            "provider": PaymentProvider.STRIPE.value,
            "environment": environment,
            "status": PaymentStatus.CREATED.value,
            "expected_amount": str(order["total"]),
            "expected_currency": order["currency"],
            "idempotency_key": idempotency_key,
            "created_at": now,
            "updated_at": now,
        }
        with self.store.transaction() as conn:
            self.store.create_payment(conn, payment_row)

        session = self.stripe.create_session(
            creds,
            CheckoutSessionRequest(
                order_id=order_id,
                payment_id=payment_id,
                amount=order["total"],
                currency=order["currency"],
                buyer_email=order["buyer_email"] or "buyer@example.com",
                success_url=success_url,
                cancel_url=cancel_url,
                metadata={
                    "tenant_id": tenant_id,
                    "seller_entity": order["seller_entity"],
                },
            ),
        )
        session_id = session.get("id", "")
        with self.store.transaction() as conn:
            self.store.update_payment_status(
                conn, payment_id, PaymentStatus.PENDING, provider_ref=session_id
            )
        return {
            "ok": True,
            "checkout_session_id": session_id,
            "checkout_url": session.get("url"),
            "payment_id": payment_id,
            "environment": environment,
            "payment_channel": "checkout_session",
        }

    def start_stripe_payment_link(
        self,
        *,
        order_id: str,
        tenant_id: str,
        environment: str,
        idempotency_key: str,
        client_ip: str,
        queue_notification: bool = True,
    ) -> dict[str, Any]:
        """Shareable Stripe Payment Link (no success/cancel URLs on merchant site)."""
        if not self.store.payments_enabled():
            return {"ok": False, "error": "payments_suspended"}

        existing = self.store.get_payment_by_idempotency(idempotency_key)
        if existing:
            url = self.store.get_payment_delivery_url(existing["payment_id"])
            return {
                "ok": True,
                "payment": existing,
                "payment_url": url,
                "idempotent": True,
                "payment_channel": "payment_link",
            }

        order = self.store.get_order(order_id)
        if not order or order["tenant_id"] != tenant_id:
            return {"ok": False, "error": "order_not_found"}
        if order["status"] not in (OrderStatus.PENDING_PAYMENT.value, OrderStatus.DRAFT.value):
            return {"ok": False, "error": "order_not_payable"}
        if order["seller_entity"] != SellerEntity.INNERCHISPA_LLC.value:
            return {"ok": False, "error": "stripe_only_innerchispa_llc"}

        creds = self.broker.stripe_credentials(environment)
        if not creds:
            return {"ok": False, "error": "stripe_credentials_missing"}

        payment_id = self.store.new_payment_id()
        now = _now()
        payment_row = {
            "payment_id": payment_id,
            "order_id": order_id,
            "provider": PaymentProvider.STRIPE.value,
            "environment": environment,
            "status": PaymentStatus.CREATED.value,
            "expected_amount": str(order["total"]),
            "expected_currency": order["currency"],
            "idempotency_key": idempotency_key,
            "created_at": now,
            "updated_at": now,
        }
        with self.store.transaction() as conn:
            self.store.create_payment(conn, payment_row)

        link = self.stripe.create_payment_link(
            creds,
            CheckoutSessionRequest(
                order_id=order_id,
                payment_id=payment_id,
                amount=order["total"],
                currency=order["currency"],
                buyer_email=order["buyer_email"] or "buyer@example.com",
                success_url="https://checkout.stripe.com/placeholder",
                cancel_url="https://checkout.stripe.com/placeholder",
                metadata={
                    "tenant_id": tenant_id,
                    "seller_entity": order["seller_entity"],
                    "payment_channel": "payment_link",
                },
            ),
        )
        link_id = link.get("id", "")
        payment_url = link.get("url", "")
        with self.store.transaction() as conn:
            self.store.update_payment_status(
                conn, payment_id, PaymentStatus.PENDING, provider_ref=link_id
            )
            if queue_notification and payment_url:
                self.store.enqueue_payment_delivery(
                    conn,
                    order_id=order_id,
                    payment_id=payment_id,
                    recipient=order["buyer_email"] or "",
                    payment_url=payment_url,
                    channel="email",
                )

        return {
            "ok": True,
            "payment_link_id": link_id,
            "payment_url": payment_url,
            "payment_id": payment_id,
            "environment": environment,
            "payment_channel": "payment_link",
            "delivery_queued": bool(queue_notification and payment_url),
        }

    def list_pending_payment_deliveries(self, *, limit: int = 50) -> list[dict[str, Any]]:
        return self.store.list_pending_payment_deliveries(limit=limit)

    def handle_stripe_webhook(
        self,
        *,
        environment: str,
        payload: bytes,
        signature_header: str,
    ) -> dict[str, Any]:
        creds = self.broker.stripe_credentials(environment)
        if not creds:
            return {"ok": False, "error": "stripe_credentials_missing"}

        try:
            event = self.stripe.verify_webhook(creds, payload, signature_header)
        except Exception as exc:
            return {"ok": False, "error": "invalid_webhook", "detail": type(exc).__name__}

        event_id = str(event.get("id", ""))
        event_type = str(event.get("type", ""))
        phash = payload_sha256(payload)

        with self.store.transaction() as conn:
            if not self.store.record_webhook_once(conn, event_id, "stripe", phash, "received"):
                return {"ok": True, "duplicate": True, "event_id": event_id}

        if event_type == "checkout.session.completed":
            data = event.get("data", {}).get("object", {})
            return self._complete_checkout_from_session(creds, data)
        if event_type == "charge.refunded":
            return self._mark_refunded(event)
        if event_type == "charge.dispute.created":
            return self._mark_disputed(event)
        return {"ok": True, "ignored": True, "event_type": event_type}

    def _complete_checkout_from_session(self, creds, session_data: dict[str, Any]) -> dict[str, Any]:
        session_id = str(session_data.get("id", ""))
        meta = session_data.get("metadata") or {}
        order_id = str(meta.get("order_id", ""))
        payment_id = str(meta.get("payment_id", ""))
        order = self.store.get_order(order_id)
        payment = self.store.get_payment(payment_id)
        if not order or not payment:
            return {"ok": False, "error": "unknown_order_or_payment"}

        try:
            verified = self.stripe.verify_session_matches_order(
                creds,
                session_id,
                expected_amount=order["total"],
                expected_currency=order["currency"],
                order_id=order_id,
                payment_id=payment_id,
            )
        except ValueError as exc:
            self.guardian.record_failed_payment(order.get("buyer_email", ""), "webhook")
            return {"ok": False, "error": str(exc)}

        if verified.payment_status not in ("paid", "no_payment_required"):
            return {"ok": False, "error": "payment_not_paid", "status": verified.payment_status}

        return self._finalize_paid_order(order_id, payment_id, session_id, actor="stripe_webhook")

    def _finalize_paid_order(
        self, order_id: str, payment_id: str, provider_ref: str, actor: str
    ) -> dict[str, Any]:
        with self._fulfillment_lock:
            if self.store.fulfillment_exists(order_id):
                return {"ok": True, "fulfilled": True, "duplicate": True, "order_id": order_id}

            with self.store.transaction() as conn:
                self.store.update_payment_status(
                    conn, payment_id, PaymentStatus.SUCCEEDED, provider_ref=provider_ref
                )
                self.store.update_order_status(conn, order_id, OrderStatus.PAID)
                ent_id = f"ent_{hashlib.sha256(order_id.encode()).hexdigest()[:16]}"
                inserted = self.store.record_fulfillment(conn, order_id, ent_id, actor)
                order_snapshot = self.store.get_order(order_id) or {}
                provision = provision_from_order(order_snapshot)
                module_ids = list(provision.get("module_ids") or [])
                entitlement_row: dict[str, Any] | None = None
                if inserted:
                    self.store.update_order_status(conn, order_id, OrderStatus.FULFILLED)
                    entitlement_row = persist_entitlement(
                        entitlement_id=ent_id,
                        order_id=order_id,
                        tenant_id=str(order_snapshot.get("tenant_id", "")),
                        seller_entity=str(order_snapshot.get("seller_entity", "")),
                        module_ids=module_ids,
                        provision=provision,
                        buyer_email=str(order_snapshot.get("buyer_email", "")),
                        conn=conn,
                    )
            order = order_snapshot if order_snapshot else (self.store.get_order(order_id) or {})
            return {
                "ok": True,
                "fulfilled": True,
                "order_id": order_id,
                "entitlement_id": ent_id,
                "provision": provision,
                "entitlement": entitlement_row,
            }

    def _mark_refunded(self, event: dict[str, Any]) -> dict[str, Any]:
        # Link via metadata when present in tests; production uses charge→payment expansion later.
        meta = (event.get("data", {}).get("object", {}) or {}).get("metadata") or {}
        order_id = meta.get("order_id")
        if not order_id:
            return {"ok": True, "note": "refund_without_order_link"}
        with self.store.transaction() as conn:
            self.store.update_order_status(conn, order_id, OrderStatus.REFUNDED)
        return {"ok": True, "order_id": order_id, "status": "refunded"}

    def _mark_disputed(self, event: dict[str, Any]) -> dict[str, Any]:
        meta = (event.get("data", {}).get("object", {}) or {}).get("metadata") or {}
        order_id = meta.get("order_id")
        if not order_id:
            return {"ok": True, "note": "dispute_without_order_link"}
        with self.store.transaction() as conn:
            self.store.update_order_status(conn, order_id, OrderStatus.DISPUTED)
            self.store.store_chargeback_evidence(conn, order_id, "charge.dispute.created", event)
        return {"ok": True, "order_id": order_id, "status": "disputed"}

    def emergency_stop(self, enabled: bool) -> dict[str, Any]:
        self.store.set_payments_enabled(enabled)
        return {"payments_enabled": enabled}

    def local_provider_status(self) -> dict[str, Any]:
        return {
            "datafast": self.local_providers.status(PaymentProvider.DATAFAST),
            "payphone": self.local_providers.status(PaymentProvider.PAYPHONE),
        }

    def finance_quote(
        self, *, amount: Decimal, currency: str = "USD", direct_cost: Decimal | None = None
    ) -> dict[str, Any]:
        dc = direct_cost if direct_cost is not None else d("0")
        stripe_bd = self.finance.compute(
            gross=amount,
            currency=currency,
            schedule=STRIPE_US_CARD_DOMESTIC,
            direct_cost=dc,
            sales_commission=d("0"),
        )
        providers = self.finance.compare_providers(
            amount,
            currency,
            [STRIPE_US_CARD_DOMESTIC, DATAFAST_UNKNOWN],
            direct_cost=dc,
            sales_commission=d("0"),
        )
        return {
            "ok": True,
            "stripe": {
                "net_liquid": str(stripe_bd.net_liquid),
                "payment_fees": str(stripe_bd.payment_fees),
                "warnings": stripe_bd.warnings,
            },
            "providers": providers,
        }

    def list_tenant_entitlements(self, tenant_id: str) -> list[dict[str, Any]]:
        return self.store.list_entitlements(tenant_id)

    def reconcile_order(self, order_id: str, tenant_id: str) -> dict[str, Any] | None:
        order = self.store.get_order(order_id)
        if not order or order["tenant_id"] != tenant_id:
            return None
        fulfilled = self.store.fulfillment_exists(order_id)
        return {
            "order_id": order_id,
            "status": order["status"],
            "total": str(order["total"]),
            "currency": order["currency"],
            "fulfilled": fulfilled,
        }