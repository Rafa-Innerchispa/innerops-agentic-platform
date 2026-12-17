from __future__ import annotations

import hashlib
import os
import sqlite3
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

    def _order_billing_profile(self, order: dict[str, Any]) -> tuple[str, str | None]:
        """Return (payment_mode, recurring_interval) from immutable order lines."""
        modes: set[str] = set()
        intervals: set[str] = set()
        for line in order.get("lines") or []:
            billing_kind = str(line.get("billing_kind") or "").lower()
            interval = line.get("subscription_interval")
            if not billing_kind and not interval:
                item = self.catalog.get_for_tenant(
                    str(line.get("sku", "")), str(order.get("tenant_id", ""))
                )
                if item:
                    billing_kind = str(item.billing_kind or "").lower()
                    interval = item.subscription_interval
            if interval or billing_kind in ("monthly", "annual", "month", "year"):
                interval = interval or {"monthly": "month", "annual": "year"}.get(billing_kind)
                if interval not in ("month", "year"):
                    raise ValueError("invalid_recurring_interval")
                modes.add("subscription")
                intervals.add(str(interval))
            else:
                modes.add("payment")
        if not modes:
            return "payment", None
        if len(modes) > 1 or len(intervals) > 1:
            raise ValueError("mixed_billing_modes_not_supported")
        if "subscription" in modes:
            return "subscription", next(iter(intervals))
        return "payment", None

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
        if existing and existing["order_id"] != order_id:
            return {"ok": False, "error": "idempotency_key_conflict"}
        retryable_statuses = (PaymentStatus.CREATED.value, PaymentStatus.FAILED.value)
        if existing and existing["status"] not in retryable_statuses:
            return {
                "ok": True,
                "payment": existing,
                "idempotent": True,
                "checkout_session_id": existing.get("provider_ref"),
                "environment": existing.get("environment", environment),
                "payment_channel": "checkout_session",
            }
        if order["status"] not in (OrderStatus.PENDING_PAYMENT.value, OrderStatus.DRAFT.value):
            return {"ok": False, "error": "order_not_payable"}
        if order["seller_entity"] != SellerEntity.INNERCHISPA_LLC.value:
            return {"ok": False, "error": "stripe_only_innerchispa_llc"}
        env_err = self._validate_order_checkout_environment(order, environment)
        if env_err:
            return {"ok": False, "error": env_err}
        try:
            billing_mode, recurring_interval = self._order_billing_profile(order)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        creds = self.broker.stripe_credentials(environment)
        if not creds:
            return {"ok": False, "error": "stripe_credentials_missing"}

        if existing:
            payment_id = existing["payment_id"]
            with self.store.transaction() as conn:
                self.store.update_payment_status(conn, payment_id, PaymentStatus.CREATED)
        else:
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
            try:
                with self.store.transaction() as conn:
                    self.store.create_payment(conn, payment_row)
            except sqlite3.IntegrityError:
                if self.store.get_payment_by_idempotency(scoped_key) is None:
                    raise
                return self.start_stripe_checkout(
                    order_id=order_id,
                    tenant_id=tenant_id,
                    environment=environment,
                    idempotency_key=idempotency_key,
                    success_url=success_url,
                    cancel_url=cancel_url,
                    client_ip=client_ip,
                )

        stripe_idempotency_key = "inneros-commerce-" + hashlib.sha256(scoped_key.encode()).hexdigest()
        try:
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
                    idempotency_key=stripe_idempotency_key,
                    mode=billing_mode,
                    recurring_interval=recurring_interval,
                ),
            )
            session_id = str(session.get("id", ""))
            if not session_id:
                raise ValueError("missing_provider_reference")
        except Exception as exc:
            with self.store.transaction() as conn:
                self.store.update_payment_status(conn, payment_id, PaymentStatus.FAILED)
            return {
                "ok": False,
                "error": "stripe_provider_error",
                "detail": type(exc).__name__,
                "retryable": True,
                "payment_id": payment_id,
            }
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
            "billing_mode": billing_mode,
            "recurring_interval": recurring_interval,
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
        if existing and existing["order_id"] != order_id:
            return {"ok": False, "error": "idempotency_key_conflict"}
        retryable_statuses = (PaymentStatus.CREATED.value, PaymentStatus.FAILED.value)
        if existing and existing["status"] not in retryable_statuses:
            url = self.store.get_payment_delivery_url(existing["payment_id"])
            return {
                "ok": True,
                "payment": existing,
                "payment_url": url,
                "idempotent": True,
                "environment": existing.get("environment", environment),
                "payment_channel": "payment_link",
            }
        if order["status"] not in (OrderStatus.PENDING_PAYMENT.value, OrderStatus.DRAFT.value):
            return {"ok": False, "error": "order_not_payable"}
        if order["seller_entity"] != SellerEntity.INNERCHISPA_LLC.value:
            return {"ok": False, "error": "stripe_only_innerchispa_llc"}
        env_err = self._validate_order_checkout_environment(order, environment)
        if env_err:
            return {"ok": False, "error": env_err}
        try:
            billing_mode, recurring_interval = self._order_billing_profile(order)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        creds = self.broker.stripe_credentials(environment)
        if not creds:
            return {"ok": False, "error": "stripe_credentials_missing"}

        if existing:
            payment_id = existing["payment_id"]
            with self.store.transaction() as conn:
                self.store.update_payment_status(conn, payment_id, PaymentStatus.CREATED)
        else:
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
            try:
                with self.store.transaction() as conn:
                    self.store.create_payment(conn, payment_row)
            except sqlite3.IntegrityError:
                if self.store.get_payment_by_idempotency(scoped_key) is None:
                    raise
                return self.start_stripe_payment_link(
                    order_id=order_id,
                    tenant_id=tenant_id,
                    environment=environment,
                    idempotency_key=idempotency_key,
                    client_ip=client_ip,
                    queue_notification=queue_notification,
                )

        stripe_idempotency_key = "inneros-commerce-" + hashlib.sha256(scoped_key.encode()).hexdigest()
        try:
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
                    idempotency_key=stripe_idempotency_key,
                    mode=billing_mode,
                    recurring_interval=recurring_interval,
                ),
            )
            link_id = str(link.get("id", ""))
            payment_url = str(link.get("url", ""))
            if not link_id or not payment_url:
                raise ValueError("missing_provider_reference")
        except Exception as exc:
            with self.store.transaction() as conn:
                self.store.update_payment_status(conn, payment_id, PaymentStatus.FAILED)
            return {
                "ok": False,
                "error": "stripe_provider_error",
                "detail": type(exc).__name__,
                "retryable": True,
                "payment_id": payment_id,
            }
        with self.store.transaction() as conn:
            self.store.update_payment_status(
                conn, payment_id, PaymentStatus.PENDING, provider_ref=link_id
            )
            if (
                queue_notification
                and payment_url
                and not self.store.get_payment_delivery_url(payment_id)
            ):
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
            "billing_mode": billing_mode,
            "recurring_interval": recurring_interval,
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
            return {"ok": False, "error": "stripe_credentials_missing", "retryable": True}

        try:
            event = self.stripe.verify_webhook(creds, payload, signature_header)
        except Exception as exc:
            return {"ok": False, "error": "invalid_webhook", "detail": type(exc).__name__}

        event_id = str(event.get("id", "")).strip()
        if not event_id:
            return {"ok": False, "error": "invalid_webhook", "detail": "missing_event_id"}
        event_type = str(event.get("type", ""))
        phash = payload_sha256(payload)

        with self.store.transaction() as conn:
            claim = self.store.claim_webhook_event(conn, event_id, "stripe", phash)
        if claim == "payload_conflict":
            return {"ok": False, "error": "webhook_payload_mismatch", "event_id": event_id}
        if claim == "in_progress":
            return {
                "ok": False,
                "error": "webhook_in_progress",
                "retryable": True,
                "event_id": event_id,
            }
        if claim == "duplicate":
            existing = self.store.get_webhook_event(event_id) or {}
            outcome = str(existing.get("outcome") or "processed")
            response: dict[str, Any] = {
                "ok": True,
                "duplicate": True,
                "event_id": event_id,
                "outcome": outcome,
            }
            if outcome == "rejected":
                response["rejected"] = True
            if outcome == "pending_async":
                response["pending"] = True
            return response

        try:
            result = self._dispatch_stripe_webhook(event_type, event, creds)
        except Exception as exc:
            try:
                self._finish_webhook_event(event_id, "retryable")
            except Exception:
                pass
            return {
                "ok": False,
                "error": "webhook_processing_failed",
                "detail": type(exc).__name__,
                "retryable": True,
                "event_id": event_id,
            }

        if result.get("ok"):
            outcome = "processed"
        elif result.get("pending"):
            outcome = "pending_async"
        elif result.get("retryable"):
            outcome = "retryable"
        else:
            outcome = "rejected"
        try:
            self._finish_webhook_event(event_id, outcome)
        except Exception as exc:
            return {
                "ok": False,
                "error": "webhook_processing_failed",
                "detail": type(exc).__name__,
                "retryable": True,
                "event_id": event_id,
            }
        return {**result, "event_id": event_id}

    def _finish_webhook_event(self, event_id: str, outcome: str) -> None:
        with self.store.transaction() as conn:
            self.store.finish_webhook_event(conn, event_id, outcome)

    def _dispatch_stripe_webhook(
        self, event_type: str, event: dict[str, Any], creds: Any
    ) -> dict[str, Any]:
        data = (event.get("data") or {}).get("object") or {}
        event_id = str(event.get("id") or "")
        if event_type == "checkout.session.completed":
            return self._complete_checkout_from_session(creds, data, event_id=event_id)
        if event_type == "checkout.session.async_payment_succeeded":
            return self._complete_checkout_from_session(
                creds, data, async_event=True, event_id=event_id
            )
        if event_type == "checkout.session.async_payment_failed":
            return self._mark_checkout_async_failed(data)
        if event_type in ("invoice.paid", "invoice.payment_succeeded"):
            return self._handle_invoice_paid(data, event_id)
        if event_type == "invoice.payment_failed":
            return self._handle_invoice_payment_failed(data, event_id)
        if event_type == "customer.subscription.updated":
            return self._handle_subscription_event(data, event_id, deleted=False)
        if event_type == "customer.subscription.deleted":
            return self._handle_subscription_event(data, event_id, deleted=True)
        if event_type == "charge.refunded":
            return self._mark_refunded(event, creds=creds)
        if event_type == "charge.dispute.created":
            return self._mark_disputed(event, creds=creds)
        return {"ok": True, "ignored": True, "event_type": event_type}

    def _complete_checkout_from_session(
        self,
        creds,
        session_data: dict[str, Any],
        *,
        async_event: bool = False,
        event_id: str = "",
    ) -> dict[str, Any]:
        session_id = str(session_data.get("id", ""))
        meta = session_data.get("metadata") or {}
        if session_id and (not meta.get("order_id") or not meta.get("payment_id")):
            try:
                fetched = self.stripe.retrieve_session(creds, session_id)
            except Exception:
                raise
            meta = fetched.get("metadata") or meta
        order_id = str(meta.get("order_id", ""))
        payment_id = str(meta.get("payment_id", ""))
        order = self.store.get_order(order_id)
        payment = self.store.get_payment(payment_id)
        if (
            not session_id
            or not order
            or not payment
            or payment["order_id"] != order_id
            or payment.get("environment") != creds.environment
        ):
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
            if async_event:
                return {
                    "ok": False,
                    "error": "payment_not_paid",
                    "status": verified.payment_status,
                    "retryable": True,
                }
            if verified.payment_status == "unpaid":
                return {
                    "ok": False,
                    "error": "payment_not_paid",
                    "status": verified.payment_status,
                    "pending": True,
                }
            return {"ok": False, "error": "payment_not_paid", "status": verified.payment_status}

        try:
            _, recurring_interval = self._order_billing_profile(order)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if verified.mode == "subscription" and not verified.subscription_id:
            return {
                "ok": False,
                "error": "subscription_reference_missing",
                "retryable": True,
            }
        return self._finalize_paid_order(
            order_id,
            payment_id,
            session_id,
            actor="stripe_webhook",
            event_id=event_id,
            billing_mode=verified.mode,
            subscription_id=verified.subscription_id,
            recurring_interval=recurring_interval,
            environment=creds.environment,
            customer_id=verified.customer_id,
        )

    def _mark_checkout_async_failed(self, session_data: dict[str, Any]) -> dict[str, Any]:
        meta = session_data.get("metadata") or {}
        order_id = str(meta.get("order_id", ""))
        payment_id = str(meta.get("payment_id", ""))
        order = self.store.get_order(order_id)
        payment = self.store.get_payment(payment_id)
        if not order or not payment or payment["order_id"] != order_id:
            return {"ok": False, "error": "unknown_order_or_payment"}
        terminal_payment_statuses = (
            PaymentStatus.SUCCEEDED.value,
            PaymentStatus.REFUNDED.value,
            PaymentStatus.DISPUTED.value,
        )
        if self.store.fulfillment_exists(order_id) or payment["status"] in terminal_payment_statuses:
            return {
                "ok": True,
                "ignored": True,
                "note": "payment_already_finalized",
                "order_id": order_id,
                "payment_id": payment_id,
            }
        with self.store.transaction() as conn:
            self.store.update_payment_status(conn, payment_id, PaymentStatus.FAILED)
        return {
            "ok": True,
            "order_id": order_id,
            "payment_id": payment_id,
            "status": PaymentStatus.FAILED.value,
        }

    @staticmethod
    def _amount_from_minor(value: Any) -> str:
        try:
            cents = int(value or 0)
        except (TypeError, ValueError):
            cents = 0
        return str((Decimal(cents) / Decimal(100)).quantize(Decimal("0.01")))

    @staticmethod
    def _iso_from_unix(value: Any) -> str | None:
        try:
            ts = int(value)
        except (TypeError, ValueError):
            return None
        if ts <= 0:
            return None
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()

    @staticmethod
    def _invoice_subscription_id(invoice: dict[str, Any]) -> str:
        sid = str(invoice.get("subscription") or "")
        if sid:
            return sid
        parent = invoice.get("parent") or {}
        details = parent.get("subscription_details") or {}
        return str(details.get("subscription") or "")

    def _invoice_period_end(self, invoice: dict[str, Any]) -> str | None:
        ends: list[int] = []
        lines = ((invoice.get("lines") or {}).get("data") or [])
        for line in lines:
            period = line.get("period") or {}
            if period.get("end"):
                try:
                    ends.append(int(period["end"]))
                except (TypeError, ValueError):
                    pass
        if ends:
            return self._iso_from_unix(max(ends))
        return self._iso_from_unix(invoice.get("period_end"))

    def _handle_invoice_paid(self, invoice: dict[str, Any], event_id: str) -> dict[str, Any]:
        subscription_id = self._invoice_subscription_id(invoice)
        if not subscription_id:
            return {"ok": True, "ignored": True, "note": "invoice_without_subscription"}
        sub = self.store.get_subscription(subscription_id)
        if not sub:
            return {
                "ok": False,
                "error": "unknown_subscription",
                "retryable": True,
                "subscription_id": subscription_id,
            }
        invoice_id = str(invoice.get("id") or event_id)
        period_end = self._invoice_period_end(invoice)
        amount_minor = invoice.get("amount_paid")
        if amount_minor is None:
            amount_minor = invoice.get("amount_due")
        amount = self._amount_from_minor(amount_minor)
        currency = str(invoice.get("currency") or sub["currency"]).upper()
        customer_id = str(invoice.get("customer") or "") or None
        with self.store.transaction() as conn:
            self.store.update_subscription(
                conn,
                subscription_id,
                status="active",
                customer_id=customer_id,
                current_period_end=period_end,
            )
            self.store.record_transaction(
                conn,
                {
                    "provider": PaymentProvider.STRIPE.value,
                    "environment": sub["environment"],
                    "kind": "invoice_paid",
                    "provider_ref": invoice_id,
                    "event_id": event_id or None,
                    "order_id": sub["order_id"],
                    "payment_id": sub["payment_id"],
                    "subscription_id": subscription_id,
                    "amount": amount,
                    "currency": currency,
                    "status": "paid",
                    "metadata": {
                        "invoice_id": invoice_id,
                        "billing_reason": invoice.get("billing_reason"),
                        "current_period_end": period_end,
                    },
                },
            )
        return {
            "ok": True,
            "subscription_id": subscription_id,
            "order_id": sub["order_id"],
            "status": "active",
            "current_period_end": period_end,
            "amount": amount,
            "currency": currency,
        }

    def _handle_invoice_payment_failed(
        self, invoice: dict[str, Any], event_id: str
    ) -> dict[str, Any]:
        subscription_id = self._invoice_subscription_id(invoice)
        if not subscription_id:
            return {"ok": True, "ignored": True, "note": "invoice_without_subscription"}
        sub = self.store.get_subscription(subscription_id)
        if not sub:
            return {
                "ok": False,
                "error": "unknown_subscription",
                "retryable": True,
                "subscription_id": subscription_id,
            }
        invoice_id = str(invoice.get("id") or event_id)
        amount_minor = invoice.get("amount_due")
        if amount_minor is None:
            amount_minor = invoice.get("amount_remaining")
        amount = self._amount_from_minor(amount_minor)
        currency = str(invoice.get("currency") or sub["currency"]).upper()
        customer_id = str(invoice.get("customer") or "") or None
        with self.store.transaction() as conn:
            self.store.update_subscription(
                conn,
                subscription_id,
                status="past_due",
                customer_id=customer_id,
            )
            self.store.record_transaction(
                conn,
                {
                    "provider": PaymentProvider.STRIPE.value,
                    "environment": sub["environment"],
                    "kind": "invoice_payment_failed",
                    "provider_ref": invoice_id,
                    "event_id": event_id or None,
                    "order_id": sub["order_id"],
                    "payment_id": sub["payment_id"],
                    "subscription_id": subscription_id,
                    "amount": amount,
                    "currency": currency,
                    "status": "failed",
                    "metadata": {
                        "invoice_id": invoice_id,
                        "billing_reason": invoice.get("billing_reason"),
                        "attempt_count": invoice.get("attempt_count"),
                        "next_payment_attempt": invoice.get("next_payment_attempt"),
                    },
                },
            )
        return {
            "ok": True,
            "subscription_id": subscription_id,
            "order_id": sub["order_id"],
            "status": "past_due",
            "amount": amount,
            "currency": currency,
        }

    def _handle_subscription_event(
        self, subscription: dict[str, Any], event_id: str, *, deleted: bool
    ) -> dict[str, Any]:
        subscription_id = str(subscription.get("id") or "")
        if not subscription_id:
            return {"ok": True, "ignored": True, "note": "subscription_without_id"}
        local = self.store.get_subscription(subscription_id)
        if not local:
            return {
                "ok": False,
                "error": "unknown_subscription",
                "retryable": True,
                "subscription_id": subscription_id,
            }
        status = "canceled" if deleted else str(subscription.get("status") or "active")
        cancel_at_period_end = bool(subscription.get("cancel_at_period_end"))
        period_end_raw = subscription.get("current_period_end")
        if not period_end_raw:
            items = ((subscription.get("items") or {}).get("data") or [])
            if items:
                period_end_raw = items[0].get("current_period_end")
        period_end = self._iso_from_unix(period_end_raw)
        customer_id = str(subscription.get("customer") or "") or None
        with self.store.transaction() as conn:
            self.store.update_subscription(
                conn,
                subscription_id,
                status=status,
                customer_id=customer_id,
                current_period_end=period_end,
                cancel_at_period_end=cancel_at_period_end,
            )
            if status in ("canceled", "incomplete_expired") or deleted:
                self.store.update_entitlement_status_by_order(
                    conn, local["order_id"], "cancelled"
                )
            elif status in ("active", "trialing"):
                self.store.update_entitlement_status_by_order(
                    conn, local["order_id"], "active"
                )
            self.store.record_transaction(
                conn,
                {
                    "provider": PaymentProvider.STRIPE.value,
                    "environment": local["environment"],
                    "kind": "subscription_deleted" if deleted else "subscription_updated",
                    "provider_ref": event_id or f"{subscription_id}:{status}",
                    "event_id": event_id or None,
                    "order_id": local["order_id"],
                    "payment_id": local["payment_id"],
                    "subscription_id": subscription_id,
                    "amount": None,
                    "currency": local["currency"],
                    "status": status,
                    "metadata": {
                        "cancel_at_period_end": cancel_at_period_end,
                        "current_period_end": period_end,
                    },
                },
            )
        return {
            "ok": True,
            "subscription_id": subscription_id,
            "order_id": local["order_id"],
            "status": status,
            "cancel_at_period_end": cancel_at_period_end,
            "current_period_end": period_end,
        }

    def _finalize_paid_order(
        self,
        order_id: str,
        payment_id: str,
        provider_ref: str,
        actor: str,
        *,
        event_id: str = "",
        billing_mode: str = "payment",
        subscription_id: str = "",
        recurring_interval: str | None = None,
        environment: str = "test",
        customer_id: str = "",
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
                        tenant_id=str(
                            provision.get("tenant_id")
                            or order_snapshot.get("tenant_id", "")
                        ),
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
                now = _now()
                if billing_mode == "subscription" and subscription_id:
                    created = self.store.create_subscription(
                        conn,
                        {
                            "subscription_id": subscription_id,
                            "order_id": order_id,
                            "payment_id": payment_id,
                            "tenant_id": str(order_snapshot.get("tenant_id", "")),
                            "seller_entity": str(order_snapshot.get("seller_entity", "")),
                            "environment": environment,
                            "status": "active",
                            "interval": recurring_interval or "month",
                            "amount": str(order_snapshot.get("total", "")),
                            "currency": str(order_snapshot.get("currency", "")),
                            "customer_id": customer_id or None,
                            "current_period_start": None,
                            "current_period_end": None,
                            "cancel_at_period_end": False,
                            "created_at": now,
                            "updated_at": now,
                        },
                    )
                    if not created:
                        self.store.update_subscription(
                            conn,
                            subscription_id,
                            status="active",
                            customer_id=customer_id or None,
                        )
                    self.store.record_transaction(
                        conn,
                        {
                            "provider": PaymentProvider.STRIPE.value,
                            "environment": environment,
                            "kind": "subscription_started",
                            "provider_ref": provider_ref,
                            "event_id": event_id or None,
                            "order_id": order_id,
                            "payment_id": payment_id,
                            "subscription_id": subscription_id,
                            "amount": None,
                            "currency": str(order_snapshot.get("currency", "")),
                            "status": "active",
                            "metadata": {
                                "interval": recurring_interval,
                                "customer_id": customer_id,
                                "actor": actor,
                            },
                        },
                    )
                else:
                    self.store.record_transaction(
                        conn,
                        {
                            "provider": PaymentProvider.STRIPE.value,
                            "environment": environment,
                            "kind": "payment",
                            "provider_ref": provider_ref,
                            "event_id": event_id or None,
                            "order_id": order_id,
                            "payment_id": payment_id,
                            "subscription_id": None,
                            "amount": str(order_snapshot.get("total", "")),
                            "currency": str(order_snapshot.get("currency", "")),
                            "status": "succeeded",
                            "metadata": {"actor": actor},
                        },
                    )
            order = order_snapshot if order_snapshot else (self.store.get_order(order_id) or {})
            return {
                "ok": True,
                "fulfilled": True,
                "order_id": order_id,
                "entitlement_id": ent_id,
                "provision": provision,
                "entitlement": entitlement_row,
                **({"subscription_id": subscription_id} if subscription_id else {}),
            }

    def _resolve_order_link(
        self, event: dict[str, Any], creds: Any | None = None
    ) -> tuple[str, str]:
        obj = (event.get("data") or {}).get("object") or {}
        meta = obj.get("metadata") or {}
        order_id = str(meta.get("order_id") or "")
        payment_id = str(meta.get("payment_id") or "")
        if order_id and payment_id:
            return order_id, payment_id
        payment_intent = obj.get("payment_intent")
        intent_meta: dict[str, Any] = {}
        if isinstance(payment_intent, dict):
            intent_meta = payment_intent.get("metadata") or {}
        elif payment_intent and creds is not None:
            intent = self.stripe.retrieve_payment_intent(creds, str(payment_intent))
            intent_meta = intent.get("metadata") or {}
        order_id = order_id or str(intent_meta.get("order_id") or "")
        payment_id = payment_id or str(intent_meta.get("payment_id") or "")
        return order_id, payment_id

    def _mark_refunded(
        self, event: dict[str, Any], *, creds: Any | None = None
    ) -> dict[str, Any]:
        order_id, payment_id = self._resolve_order_link(event, creds)
        if not order_id:
            return {"ok": True, "note": "refund_without_order_link"}
        if not self.store.get_order(order_id):
            return {"ok": False, "error": "unknown_order"}
        payment = self.store.get_payment(payment_id) if payment_id else None
        obj = (event.get("data") or {}).get("object") or {}
        event_id = str(event.get("id") or "")
        with self.store.transaction() as conn:
            self.store.update_order_status(conn, order_id, OrderStatus.REFUNDED)
            if payment and payment["order_id"] == order_id:
                self.store.update_payment_status(conn, payment_id, PaymentStatus.REFUNDED)
            self.store.record_transaction(
                conn,
                {
                    "provider": PaymentProvider.STRIPE.value,
                    "environment": str(payment.get("environment") if payment else "test"),
                    "kind": "refund",
                    "provider_ref": event_id or str(obj.get("id") or order_id),
                    "event_id": event_id or None,
                    "order_id": order_id,
                    "payment_id": payment_id or None,
                    "subscription_id": None,
                    "amount": self._amount_from_minor(obj.get("amount_refunded")),
                    "currency": str(obj.get("currency") or "usd").upper(),
                    "status": "refunded",
                    "metadata": {"charge_id": obj.get("id")},
                },
            )
        return {"ok": True, "order_id": order_id, "status": "refunded"}

    def _mark_disputed(
        self, event: dict[str, Any], *, creds: Any | None = None
    ) -> dict[str, Any]:
        order_id, payment_id = self._resolve_order_link(event, creds)
        if not order_id:
            return {"ok": True, "note": "dispute_without_order_link"}
        if not self.store.get_order(order_id):
            return {"ok": False, "error": "unknown_order"}
        payment = self.store.get_payment(payment_id) if payment_id else None
        obj = (event.get("data") or {}).get("object") or {}
        event_id = str(event.get("id") or "")
        with self.store.transaction() as conn:
            self.store.update_order_status(conn, order_id, OrderStatus.DISPUTED)
            if payment and payment["order_id"] == order_id:
                self.store.update_payment_status(conn, payment_id, PaymentStatus.DISPUTED)
            self.store.store_chargeback_evidence(conn, order_id, "charge.dispute.created", event)
            self.store.record_transaction(
                conn,
                {
                    "provider": PaymentProvider.STRIPE.value,
                    "environment": str(payment.get("environment") if payment else "test"),
                    "kind": "dispute",
                    "provider_ref": event_id or str(obj.get("id") or order_id),
                    "event_id": event_id or None,
                    "order_id": order_id,
                    "payment_id": payment_id or None,
                    "subscription_id": None,
                    "amount": self._amount_from_minor(obj.get("amount")),
                    "currency": str(obj.get("currency") or "usd").upper(),
                    "status": str(obj.get("status") or "needs_response"),
                    "metadata": {"dispute_id": obj.get("id"), "reason": obj.get("reason")},
                },
            )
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
        result: dict[str, Any] = {
            "order_id": order_id,
            "status": order["status"],
            "total": str(order["total"]),
            "currency": order["currency"],
            "fulfilled": fulfilled,
        }
        subscription = self.store.get_subscription_by_order(order_id)
        if subscription:
            result["subscription"] = {
                "subscription_id": subscription["subscription_id"],
                "status": subscription["status"],
                "interval": subscription["interval"],
                "current_period_end": subscription.get("current_period_end"),
                "cancel_at_period_end": subscription["cancel_at_period_end"],
            }
        return result

    def list_transactions(
        self, *, limit: int = 200, order_id: str | None = None
    ) -> list[dict[str, Any]]:
        return self.store.list_transactions(limit=limit, order_id=order_id)

    def transaction_summary(self) -> dict[str, Any]:
        rows = self.store.list_transactions(limit=10000)
        totals: dict[tuple[str, str], Decimal] = {}
        for row in rows:
            if row.get("amount") in (None, ""):
                continue
            key = (str(row.get("currency") or ""), str(row.get("kind") or ""))
            try:
                value = Decimal(str(row["amount"]))
            except Exception:
                continue
            totals[key] = totals.get(key, d("0")) + value
        return {
            "count": len(rows),
            "totals": [
                {"currency": currency, "kind": kind, "amount": str(amount)}
                for (currency, kind), amount in sorted(totals.items())
            ],
        }

    def list_subscriptions(self, *, limit: int = 100) -> list[dict[str, Any]]:
        return self.store.list_subscriptions(limit=limit)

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
                    tenant_id=str(
                        provision.get("tenant_id")
                        or order_snapshot.get("tenant_id", "")
                    ),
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
