from __future__ import annotations

import hashlib
import os
import threading
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from inneros_commerce.catalog import CatalogService
from inneros_commerce.commerce_auth import issue_order_access_token
from inneros_commerce.commercial_permissions import assert_checkout_environment, buyer_catalog_payload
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


def _scoped_idempotency_key(
    *,
    seller_entity: str,
    tenant_id: str,
    environment: str,
    client_key: str,
) -> str:
    composite = f"{seller_entity}|{tenant_id}|{environment}|{client_key}".strip()
    if len(composite) <= 240:
        return composite
    return hashlib.sha256(composite.encode()).hexdigest()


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
        from inneros_commerce.catalog_admin import initialize
        initialize(self.store)
        from inneros_commerce.second_brain import initialize as initialize_second_brain
        initialize_second_brain(self.store)
        self.catalog.offer_store = self.store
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
        return [buyer_catalog_payload(i) for i in rows]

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
        order_intent: str = "checkout",
        notify_buyer: bool = True,
    ) -> dict[str, Any]:
        cart = [CartLine(sku=str(x["sku"]), quantity=int(x["quantity"])) for x in lines]
        intent = "checkout" if order_intent == "checkout" else "order"
        try:
            quote = self.pricing.quote(
                seller_entity=seller_entity, tenant_id=tenant_id, lines=cart, intent=intent
            )
        except PermissionError as exc:
            return {"ok": False, "error": str(exc)}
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
            if notify_buyer and order_intent == "order":
                self.store.enqueue_email(
                    conn,
                    template="order_pending_payment",
                    recipient=buyer_email,
                    payload={
                        "order_id": order_id,
                        "total": str(quote.total),
                        "currency": quote.currency,
                        "buyer_email": buyer_email.lower(),
                    },
                )
        order = self.store.get_order(order_id)
        token = issue_order_access_token(
            order_id=order_id, tenant_id=tenant_id, buyer_email=buyer_email
        )
        return {
            "ok": True,
            "order": order,
            "quote": quote,
            "order_access_token": token or None,
        }

    def create_orders_from_mixed_cart(
        self,
        *,
        tenant_id: str,
        lines: list[dict[str, Any]],
        buyer_email: str,
        terms_version: str,
        client_ip: str,
        user_agent: str = "",
        order_intent: str = "checkout",
    ) -> dict[str, Any]:
        buckets: dict[SellerEntity, list[dict[str, Any]]] = {}
        for line in lines:
            sku = str(line["sku"])
            item = self.catalog.get_for_tenant(sku, tenant_id)
            if not item:
                return {"ok": False, "error": "unknown_sku", "sku": sku}
            buckets.setdefault(item.seller_entity, []).append(line)
        orders: list[dict[str, Any]] = []
        for seller, seller_lines in buckets.items():
            created = self.create_order(
                seller_entity=seller,
                tenant_id=tenant_id,
                lines=seller_lines,
                buyer_email=buyer_email,
                terms_version=terms_version,
                client_ip=client_ip,
                user_agent=user_agent,
                order_intent=order_intent,
            )
            if not created.get("ok"):
                return created
            orders.append(created)
        return {"ok": True, "orders": orders, "seller_count": len(orders)}

    def create_commercial_quote(
        self,
        *,
        seller_entity: SellerEntity,
        tenant_id: str,
        lines: list[dict[str, Any]],
        buyer_email: str,
        notes: str = "",
    ) -> dict[str, Any]:
        cart = [CartLine(sku=str(x["sku"]), quantity=int(x["quantity"])) for x in lines]
        try:
            priced = self.pricing.quote(
                seller_entity=seller_entity, tenant_id=tenant_id, lines=cart, intent="quote"
            )
        except PermissionError as exc:
            return {"ok": False, "error": str(exc)}
        quote_id = self.store.new_quote_id()
        reference_code = f"ICQ-{quote_id[-8:].upper()}"
        now = _now()
        row = {
            "quote_id": quote_id,
            "tenant_id": tenant_id,
            "seller_entity": seller_entity.value,
            "buyer_email": buyer_email.lower(),
            "lines": [
                line.__dict__ | {"unit_price": str(line.unit_price), "line_total": str(line.line_total)}
                for line in priced.lines
            ],
            "notes": notes,
            "status": "submitted",
            "reference_code": reference_code,
            "created_at": now,
            "updated_at": now,
        }
        with self.store.transaction() as conn:
            self.store.create_quote(conn, row)
            if tenant_id == "storefront":
                import os
                owner_email = os.environ.get("INNEROS_COMMERCE_OWNER_EMAIL", "").strip()
                if owner_email:
                    self.store.enqueue_email(conn, template="owner_quote_received", recipient=owner_email,
                        payload={"reference_code":reference_code,"buyer_email":buyer_email.lower(),
                                 "seller_entity":seller_entity.value,"notes":notes,"lines":row["lines"]})
            self.store.enqueue_email(
                conn,
                template="quote_submitted",
                recipient=buyer_email,
                payload={
                    "reference_code": reference_code,
                    "quote_id": quote_id,
                    "buyer_email": buyer_email.lower(),
                    "seller_entity": seller_entity.value,
                },
            )
        return {"ok": True, "quote": self.store.get_quote(quote_id), "reference_code": reference_code}

    def _validate_order_checkout_environment(self, order: dict[str, Any], environment: str) -> str | None:
        for line in order.get("lines") or []:
            item = self.catalog.get_for_tenant(str(line.get("sku", "")), order["tenant_id"])
            if not item:
                return "unknown_sku"
            try:
                assert_checkout_environment(item, environment)
            except (PermissionError, ValueError) as exc:
                return str(exc)
        return None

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

        order = self.store.get_order(order_id)
        if not order or order["tenant_id"] != tenant_id:
            return {"ok": False, "error": "order_not_found"}
        scoped_key = _scoped_idempotency_key(
            seller_entity=str(order["seller_entity"]),
            tenant_id=tenant_id,
            environment=environment,
            client_key=idempotency_key,
        )
        existing = self.store.get_payment_by_idempotency(scoped_key)
        if existing:
            return {"ok": True, "payment": existing, "idempotent": True}
        if order["status"] not in (OrderStatus.PENDING_PAYMENT.value, OrderStatus.DRAFT.value):
            return {"ok": False, "error": "order_not_payable"}
        if order["seller_entity"] != SellerEntity.INNERCHISPA_LLC.value:
            return {"ok": False, "error": "stripe_only_innerchispa_llc"}
        env_err = self._validate_order_checkout_environment(order, environment)
        if env_err:
            return {"ok": False, "error": env_err}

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
            "idempotency_key": scoped_key,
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

        order = self.store.get_order(order_id)
        if not order or order["tenant_id"] != tenant_id:
            return {"ok": False, "error": "order_not_found"}
        scoped_key = _scoped_idempotency_key(
            seller_entity=str(order["seller_entity"]),
            tenant_id=tenant_id,
            environment=environment,
            client_key=idempotency_key,
        )
        existing = self.store.get_payment_by_idempotency(scoped_key)
        if existing:
            url = self.store.get_payment_delivery_url(existing["payment_id"])
            return {
                "ok": True,
                "payment": existing,
                "payment_url": url,
                "idempotent": True,
                "payment_channel": "payment_link",
            }
        if order["status"] not in (OrderStatus.PENDING_PAYMENT.value, OrderStatus.DRAFT.value):
            return {"ok": False, "error": "order_not_payable"}
        if order["seller_entity"] != SellerEntity.INNERCHISPA_LLC.value:
            return {"ok": False, "error": "stripe_only_innerchispa_llc"}
        env_err = self._validate_order_checkout_environment(order, environment)
        if env_err:
            return {"ok": False, "error": env_err}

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
            "idempotency_key": scoped_key,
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
                    buyer_email = str(order_snapshot.get("buyer_email", "")).strip().lower()
                    seller_entity = str(order_snapshot.get("seller_entity", ""))
                    paid_payload = {
                        "order_id": order_id,
                        "total": str(order_snapshot.get("total", "")),
                        "currency": str(order_snapshot.get("currency", "")),
                        "buyer_email": buyer_email,
                        "seller_entity": seller_entity,
                    }
                    if buyer_email:
                        self.store.enqueue_email(
                            conn,
                            template="order_paid",
                            recipient=buyer_email,
                            payload=paid_payload,
                        )
                    owner_email = os.environ.get("INNEROS_COMMERCE_OWNER_EMAIL", "").strip().lower()
                    if owner_email:
                        self.store.enqueue_email(
                            conn,
                            template="owner_order_paid",
                            recipient=owner_email,
                            payload=paid_payload,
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

    def list_catalog_families(self, seller_entity: SellerEntity, *, storefront: bool = True) -> list[dict[str, Any]]:
        return self.catalog.list_families(seller_entity, storefront=storefront)

    def payment_methods(self) -> dict[str, Any]:
        import os
        if os.environ.get("INNEROS_COMMERCE_MANAGED_STOREFRONT") == "true":
            environments = [env for env in ("test", "live") if self.broker.stripe_credentials(env)]
            return {"stripe":{"checkout":True,"payment_link":False,"enabled":self.store.payments_enabled(),"environments":environments},
                    "coordinated_transfer":{"enabled":True,"auto_activation":False},"datafast":{"enabled":False}}
        return {
            "stripe": {"checkout": True, "payment_link": True, "environments": ["test", "live"]},
            "datafast": self.local_providers.status(PaymentProvider.DATAFAST),
            "payphone": self.local_providers.status(PaymentProvider.PAYPHONE),
            "coordinated_transfer": {"enabled": True, "auto_activation": False},
        }

    def operator_confirm_payment(self, order_id: str) -> dict[str, Any]:
        order = self.store.get_order(order_id)
        if not order:
            return {"ok": False, "error": "order_not_found"}
        if order["status"] != OrderStatus.PENDING_PAYMENT.value:
            return {"ok": False, "error": "invalid_status", "status": order["status"]}
        with self.store.transaction() as conn:
            self.store.update_order_status(conn, order_id, OrderStatus.PAID)
        return {"ok": True, "order_id": order_id, "status": OrderStatus.PAID.value, "activated": False}

    def operator_activate_order(self, order_id: str, *, actor: str = "operator") -> dict[str, Any]:
        order = self.store.get_order(order_id)
        if not order:
            return {"ok": False, "error": "order_not_found"}
        if order["status"] != OrderStatus.PAID.value:
            return {"ok": False, "error": "payment_required", "status": order["status"]}
        if self.store.fulfillment_exists(order_id):
            return {"ok": True, "order_id": order_id, "fulfilled": True, "duplicate": True}
        ent_id = f"ent_{hashlib.sha256(order_id.encode()).hexdigest()[:16]}"
        with self.store.transaction() as conn:
            inserted = self.store.record_fulfillment(conn, order_id, ent_id, actor)
            order_snapshot = self.store.get_order(order_id) or {}
            provision = provision_from_order(order_snapshot)
            module_ids = list(provision.get("module_ids") or [])
            entitlement_row = None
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
        return {
            "ok": True,
            "order_id": order_id,
            "fulfilled": True,
            "entitlement_id": ent_id,
            "entitlement": entitlement_row,
        }

    def process_email_outbox(self, *, limit: int = 25) -> dict[str, Any]:
        from inneros_commerce.email_worker import process_commerce_email_batch

        return process_commerce_email_batch(self.store, limit=limit)
