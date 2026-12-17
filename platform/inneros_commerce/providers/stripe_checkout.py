from __future__ import annotations

import hashlib
import hmac
import inspect
import json
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Protocol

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
    idempotency_key: str = ""
    mode: str = "payment"
    recurring_interval: str | None = None


@dataclass
class VerifiedCheckout:
    session_id: str
    payment_status: str
    amount_total: int
    currency: str
    order_id: str
    payment_id: str
    seller_entity: str
    mode: str = "payment"
    subscription_id: str = ""
    customer_id: str = ""


class StripeTransport(Protocol):
    def create_checkout_session(self, creds: StripeCredentials, params: dict[str, Any]) -> dict[str, Any]: ...

    def create_payment_link(self, creds: StripeCredentials, params: dict[str, Any]) -> dict[str, Any]: ...

    def retrieve_checkout_session(
        self, creds: StripeCredentials, session_id: str
    ) -> dict[str, Any]: ...

    def retrieve_payment_intent(
        self, creds: StripeCredentials, payment_intent_id: str
    ) -> dict[str, Any]: ...


class RealStripeTransport:
    def __init__(self, client_factory: Callable[..., Any] | None = None) -> None:
        self._client_factory = client_factory

    def _client(self, creds: StripeCredentials) -> Any:
        factory = self._client_factory or stripe.StripeClient
        return factory(api_key=creds.secret_key)

    @staticmethod
    def _as_dict(obj: Any) -> dict[str, Any]:
        return obj if isinstance(obj, dict) else obj.to_dict()

    def create_checkout_session(
        self,
        creds: StripeCredentials,
        params: dict[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        sessions = self._client(creds).checkout.sessions
        if idempotency_key:
            session = sessions.create(params, options={"idempotency_key": idempotency_key})
        else:
            session = sessions.create(params)
        return self._as_dict(session)

    def create_payment_link(
        self,
        creds: StripeCredentials,
        params: dict[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        payment_links = self._client(creds).payment_links
        if idempotency_key:
            link = payment_links.create(params, options={"idempotency_key": idempotency_key})
        else:
            link = payment_links.create(params)
        return self._as_dict(link)

    def retrieve_checkout_session(
        self, creds: StripeCredentials, session_id: str
    ) -> dict[str, Any]:
        session = self._client(creds).checkout.sessions.retrieve(session_id)
        return self._as_dict(session)

    def retrieve_payment_intent(
        self, creds: StripeCredentials, payment_intent_id: str
    ) -> dict[str, Any]:
        intent = self._client(creds).payment_intents.retrieve(payment_intent_id)
        return self._as_dict(intent)


def _invoke_create(
    method: Callable[..., dict[str, Any]],
    creds: StripeCredentials,
    params: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    """Pass idempotency through when supported, keeping older test transports compatible."""
    if not idempotency_key:
        return method(creds, params)
    try:
        signature = inspect.signature(method)
    except (TypeError, ValueError):
        return method(creds, params)
    accepts_keyword = "idempotency_key" in signature.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in signature.parameters.values()
    )
    if accepts_keyword:
        return method(creds, params, idempotency_key=idempotency_key)
    return method(creds, params)


class StripeCheckoutProvider:
    def __init__(self, transport: StripeTransport | None = None) -> None:
        self.transport = transport or RealStripeTransport()

    def retrieve_session(self, creds: StripeCredentials, session_id: str) -> dict[str, Any]:
        return self.transport.retrieve_checkout_session(creds, session_id)

    def retrieve_payment_intent(
        self, creds: StripeCredentials, payment_intent_id: str
    ) -> dict[str, Any]:
        return self.transport.retrieve_payment_intent(creds, payment_intent_id)

    def create_session(
        self, creds: StripeCredentials, req: CheckoutSessionRequest
    ) -> dict[str, Any]:
        amount_minor = minor_units(req.amount, req.currency)
        meta = {
            "order_id": req.order_id,
            "payment_id": req.payment_id,
            **req.metadata,
        }
        mode = "subscription" if req.mode == "subscription" else "payment"
        price_data: dict[str, Any] = {
            "currency": req.currency.lower(),
            "unit_amount": amount_minor,
            "product_data": {"name": f"Order {req.order_id}"},
        }
        if mode == "subscription":
            if req.recurring_interval not in ("month", "year"):
                raise ValueError("invalid_recurring_interval")
            price_data["recurring"] = {"interval": req.recurring_interval}
        params: dict[str, Any] = {
            "mode": mode,
            "customer_email": req.buyer_email,
            "success_url": req.success_url,
            "cancel_url": req.cancel_url,
            "client_reference_id": req.order_id,
            "metadata": meta,
            "line_items": [
                {
                    "price_data": price_data,
                    "quantity": 1,
                }
            ],
        }
        if mode == "subscription":
            params["subscription_data"] = {"metadata": meta}
        else:
            params["payment_intent_data"] = {"metadata": meta}
        return _invoke_create(
            self.transport.create_checkout_session,
            creds,
            params,
            req.idempotency_key,
        )

    def create_payment_link(
        self, creds: StripeCredentials, req: CheckoutSessionRequest
    ) -> dict[str, Any]:
        amount_minor = minor_units(req.amount, req.currency)
        meta = {
            "order_id": req.order_id,
            "payment_id": req.payment_id,
            **req.metadata,
        }
        mode = "subscription" if req.mode == "subscription" else "payment"
        price_data: dict[str, Any] = {
            "currency": req.currency.lower(),
            "unit_amount": amount_minor,
            "product_data": {"name": f"Order {req.order_id}"},
        }
        if mode == "subscription":
            if req.recurring_interval not in ("month", "year"):
                raise ValueError("invalid_recurring_interval")
            price_data["recurring"] = {"interval": req.recurring_interval}
        params: dict[str, Any] = {
            "metadata": meta,
            "line_items": [
                {
                    "price_data": price_data,
                    "quantity": 1,
                }
            ],
            "after_completion": {"type": "hosted_confirmation"},
        }
        if mode == "subscription":
            params["subscription_data"] = {"metadata": meta}
        else:
            params["payment_intent_data"] = {"metadata": meta}
        return _invoke_create(
            self.transport.create_payment_link,
            creds,
            params,
            req.idempotency_key,
        )

    def verify_webhook(
        self, creds: StripeCredentials, payload: bytes, signature_header: str
    ) -> dict[str, Any]:
        if not creds.webhook_secret:
            raise ValueError("webhook_secret_missing")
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
            mode=str(session.get("mode") or "payment"),
            subscription_id=str(session.get("subscription") or ""),
            customer_id=str(session.get("customer") or ""),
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
