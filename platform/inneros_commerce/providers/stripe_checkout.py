from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

import stripe

from inneros_commerce.credentials import StripeCredentials
from inneros_commerce.money import minor_units


@dataclass
class CheckoutSessionRequest:
    order_id: str
    payment_id: str
    amount: Decimal
    currency: str
    buyer_email: str
    success_url: str
    cancel_url: str
    metadata: dict[str, str]


@dataclass
class VerifiedCheckout:
    session_id: str
    payment_status: str
    amount_total: int
    currency: str
    order_id: str
    payment_id: str
    seller_entity: str


class StripeTransport(Protocol):
    def create_checkout_session(self, creds: StripeCredentials, params: dict[str, Any]) -> dict[str, Any]: ...

    def create_payment_link(self, creds: StripeCredentials, params: dict[str, Any]) -> dict[str, Any]: ...

    def retrieve_checkout_session(
        self, creds: StripeCredentials, session_id: str
    ) -> dict[str, Any]: ...


class RealStripeTransport:
    def create_checkout_session(self, creds: StripeCredentials, params: dict[str, Any]) -> dict[str, Any]:
        stripe.api_key = creds.secret_key
        session = stripe.checkout.Session.create(**params)
        return session if isinstance(session, dict) else session.to_dict()

    def create_payment_link(self, creds: StripeCredentials, params: dict[str, Any]) -> dict[str, Any]:
        stripe.api_key = creds.secret_key
        link = stripe.PaymentLink.create(**params)
        return link if isinstance(link, dict) else link.to_dict()

    def retrieve_checkout_session(
        self, creds: StripeCredentials, session_id: str
    ) -> dict[str, Any]:
        stripe.api_key = creds.secret_key
        session = stripe.checkout.Session.retrieve(session_id)
        return session if isinstance(session, dict) else session.to_dict()


class StripeCheckoutProvider:
    def __init__(self, transport: StripeTransport | None = None) -> None:
        self.transport = transport or RealStripeTransport()

    def create_session(
        self, creds: StripeCredentials, req: CheckoutSessionRequest
    ) -> dict[str, Any]:
        amount_minor = minor_units(req.amount, req.currency)
        meta = {
            "order_id": req.order_id,
            "payment_id": req.payment_id,
            **req.metadata,
        }
        params: dict[str, Any] = {
            "mode": "payment",
            "customer_email": req.buyer_email,
            "success_url": req.success_url,
            "cancel_url": req.cancel_url,
            "client_reference_id": req.order_id,
            "metadata": meta,
            "line_items": [
                {
                    "price_data": {
                        "currency": req.currency.lower(),
                        "unit_amount": amount_minor,
                        "product_data": {"name": f"Order {req.order_id}"},
                    },
                    "quantity": 1,
                }
            ],
        }
        return self.transport.create_checkout_session(creds, params)

    def create_payment_link(
        self, creds: StripeCredentials, req: CheckoutSessionRequest
    ) -> dict[str, Any]:
        amount_minor = minor_units(req.amount, req.currency)
        meta = {
            "order_id": req.order_id,
            "payment_id": req.payment_id,
            **req.metadata,
        }
        params: dict[str, Any] = {
            "metadata": meta,
            "line_items": [
                {
                    "price_data": {
                        "currency": req.currency.lower(),
                        "unit_amount": amount_minor,
                        "product_data": {"name": f"Order {req.order_id}"},
                    },
                    "quantity": 1,
                }
            ],
            "after_completion": {"type": "hosted_confirmation"},
        }
        return self.transport.create_payment_link(creds, params)

    def verify_webhook(
        self, creds: StripeCredentials, payload: bytes, signature_header: str
    ) -> dict[str, Any]:
        event = stripe.Webhook.construct_event(payload, signature_header, creds.webhook_secret)
        return event if isinstance(event, dict) else event.to_dict()

    def verify_session_matches_order(
        self,
        creds: StripeCredentials,
        session_id: str,
        *,
        expected_amount: Decimal,
        expected_currency: str,
        order_id: str,
        payment_id: str,
    ) -> VerifiedCheckout:
        session = self.transport.retrieve_checkout_session(creds, session_id)
        meta = session.get("metadata") or {}
        if meta.get("order_id") != order_id or meta.get("payment_id") != payment_id:
            raise ValueError("metadata_mismatch")
        amount_total = int(session.get("amount_total") or 0)
        currency = (session.get("currency") or "").upper()
        if currency != expected_currency.upper():
            raise ValueError("currency_mismatch")
        if amount_total != minor_units(expected_amount, expected_currency):
            raise ValueError("amount_mismatch")
        status = session.get("payment_status") or session.get("status")
        return VerifiedCheckout(
            session_id=session_id,
            payment_status=str(status),
            amount_total=amount_total,
            currency=currency,
            order_id=order_id,
            payment_id=payment_id,
            seller_entity=str(meta.get("seller_entity", "")),
        )


def payload_sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def dump_event_for_test(event: dict[str, Any]) -> bytes:
    return json.dumps(event, separators=(",", ":")).encode("utf-8")


def sign_webhook_for_test(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    """Stripe-compatible signature for unit tests (construct_event verification)."""
    ts = timestamp if timestamp is not None else int(time.time())
    signed = f"{ts}.".encode("utf-8") + payload
    digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={ts},v1={digest}"