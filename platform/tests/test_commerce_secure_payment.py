from __future__ import annotations

import json
import sys
import threading
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import stripe

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_commerce.catalog import CatalogService, LAB_DEMO_CATALOG
from inneros_commerce.catalog_admin import OfferEdit, save_offer
from inneros_commerce.credentials import MapCredentialBroker, StripeCredentials
from inneros_commerce.finance_engine import DATAFAST_UNKNOWN, FinanceEngine, STRIPE_US_CARD_DOMESTIC
from inneros_commerce.models import CartLine, SellerEntity
from inneros_commerce.payment_guardian import GuardianConfig, PaymentGuardian
from inneros_commerce.pricing import PricingEngine
from inneros_commerce.providers.local_disabled import DisabledLocalProviders
from inneros_commerce.providers.stripe_checkout import (
    RealStripeTransport,
    StripeCheckoutProvider,
    dump_event_for_test,
    sign_webhook_for_test,
)
from inneros_commerce.service import CommerceService
from inneros_commerce.store import CommerceStore
from inneros_commerce.money import d

TEST_STRIPE_SECRET = "sk_test_commerce_inneros_fixture"
TEST_WEBHOOK_SECRET = "whsec_test_commerce_inneros_fixture_secret_12345"


class FakeStripeTransport:
    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.payment_intents: dict[str, dict[str, Any]] = {}
        self._counter = 0
        self.checkout_idempotency_keys: list[str] = []
        self.payment_link_idempotency_keys: list[str] = []
        self.last_checkout_params: dict[str, Any] | None = None
        self.last_payment_link_params: dict[str, Any] | None = None
        self.fail_next_checkout = False
        self.fail_next_payment_link = False
        self.fail_next_retrieve = False

    def create_checkout_session(
        self,
        creds: StripeCredentials,
        params: dict[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self.checkout_idempotency_keys.append(idempotency_key or "")
        self.last_checkout_params = dict(params)
        if self.fail_next_checkout:
            self.fail_next_checkout = False
            raise RuntimeError("transient stripe checkout failure")
        self._counter += 1
        sid = f"cs_test_{self._counter}"
        amount = params["line_items"][0]["price_data"]["unit_amount"]
        meta = params.get("metadata", {})
        mode = params.get("mode", "payment")
        session = {
            "id": sid,
            "url": f"https://checkout.stripe.test/{sid}",
            "amount_total": amount,
            "currency": params["line_items"][0]["price_data"]["currency"].upper(),
            "payment_status": "paid",
            "metadata": meta,
            "mode": mode,
            "customer": "cus_test_subscription" if mode == "subscription" else None,
        }
        if mode == "subscription":
            session["subscription"] = f"sub_test_{self._counter}"
        self.sessions[sid] = session
        return session

    def retrieve_checkout_session(self, creds: StripeCredentials, session_id: str) -> dict[str, Any]:
        if self.fail_next_retrieve:
            self.fail_next_retrieve = False
            raise RuntimeError("transient stripe retrieve failure")
        return dict(self.sessions[session_id])

    def retrieve_payment_intent(
        self, creds: StripeCredentials, payment_intent_id: str
    ) -> dict[str, Any]:
        return dict(self.payment_intents[payment_intent_id])

    def create_payment_link(
        self,
        creds: StripeCredentials,
        params: dict[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self.payment_link_idempotency_keys.append(idempotency_key or "")
        self.last_payment_link_params = dict(params)
        if self.fail_next_payment_link:
            self.fail_next_payment_link = False
            raise RuntimeError("transient stripe payment link failure")
        self._counter += 1
        lid = f"plink_test_{self._counter}"
        amount = params["line_items"][0]["price_data"]["unit_amount"]
        meta = params.get("metadata", {})
        url = f"https://pay.stripe.test/{lid}"
        self.sessions[lid] = {
            "id": lid,
            "url": url,
            "amount_total": amount,
            "currency": params["line_items"][0]["price_data"]["currency"].upper(),
            "payment_status": "paid",
            "metadata": meta,
        }
        return {"id": lid, "url": url, "metadata": meta}


@pytest.fixture
def broker() -> MapCredentialBroker:
    return MapCredentialBroker(
        {
            "test": StripeCredentials(
                secret_key=TEST_STRIPE_SECRET,
                webhook_secret=TEST_WEBHOOK_SECRET,
                environment="test",
            )
        }
    )


@pytest.fixture
def commerce(broker: MapCredentialBroker) -> CommerceService:
    transport = FakeStripeTransport()
    store = CommerceStore()
    return CommerceService(
        store=store,
        catalog=CatalogService(LAB_DEMO_CATALOG),
        broker=broker,
        stripe_provider=StripeCheckoutProvider(transport=transport),
        guardian=PaymentGuardian(store, GuardianConfig(max_checkout_attempts_per_email_hour=50)),
    )


def _lines() -> list[dict[str, Any]]:
    return [{"sku": "SKU-WEB-LAUNCH", "quantity": 1}]


def test_pricing_server_authoritative() -> None:
    engine = PricingEngine(CatalogService(LAB_DEMO_CATALOG))
    quote = engine.quote(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=[CartLine("SKU-WEB-LAUNCH", 1)],
    )
    assert quote.total == Decimal("590.00")


def test_seller_entity_cannot_be_spoofed_via_sku() -> None:
    engine = PricingEngine(CatalogService(LAB_DEMO_CATALOG))
    with pytest.raises(PermissionError):
        engine.quote(
            seller_entity=SellerEntity.PCDOCTOR_SA,
            tenant_id="pcdoctor",
            lines=[CartLine("SKU-WEB-LAUNCH", 1)],
        )


def test_unpaid_session_blocks_fulfillment(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="pending@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.11",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-pending",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.11",
    )
    transport: FakeStripeTransport = commerce.stripe.transport  # type: ignore[attr-defined]
    session_id = checkout["checkout_session_id"]
    transport.sessions[session_id]["payment_status"] = "unpaid"

    event = {
        "id": "evt_pending",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": session_id,
                "metadata": {"order_id": order_id, "payment_id": checkout["payment_id"]},
            }
        },
    }
    payload = dump_event_for_test(event)
    sig = sign_webhook_for_test(payload, TEST_WEBHOOK_SECRET)
    wh = commerce.handle_stripe_webhook(environment="test", payload=payload, signature_header=sig)
    assert not wh["ok"]
    assert commerce.reconcile_order(order_id, "innerchispa")["fulfilled"] is False


def test_valid_payment_flow(commerce: CommerceService, broker: MapCredentialBroker) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="buyer@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.1",
    )
    assert created["ok"]
    order_id = created["order"]["order_id"]

    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-valid-1",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.1",
    )
    assert checkout["ok"]
    session_id = checkout["checkout_session_id"]

    event = {
        "id": "evt_test_valid_1",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": session_id,
                "metadata": {
                    "order_id": order_id,
                    "payment_id": checkout["payment_id"],
                },
            }
        },
    }
    payload = dump_event_for_test(event)
    sig = sign_webhook_for_test(payload, TEST_WEBHOOK_SECRET)
    wh = commerce.handle_stripe_webhook(environment="test", payload=payload, signature_header=sig)
    assert wh["ok"] and wh.get("fulfilled")

    rec = commerce.reconcile_order(order_id, "innerchispa")
    assert rec and rec["status"] == "fulfilled"
    ledger = commerce.list_transactions(order_id=order_id)
    assert any(
        row["kind"] == "payment"
        and row["amount"] == "590.00"
        and row["status"] == "succeeded"
        for row in ledger
    )


def test_stripe_payment_link_queues_delivery(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="link-buyer@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.20",
    )
    order_id = created["order"]["order_id"]
    link = commerce.start_stripe_payment_link(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-plink-1",
        client_ip="10.0.0.20",
    )
    assert link["ok"]
    assert link["payment_channel"] == "payment_link"
    assert link["payment_url"].startswith("https://pay.stripe.test/")
    pending = commerce.list_pending_payment_deliveries()
    assert any(p["order_id"] == order_id and p["recipient"] == "link-buyer@example.com" for p in pending)

    again = commerce.start_stripe_payment_link(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-plink-1",
        client_ip="10.0.0.20",
    )
    assert again.get("idempotent") is True
    assert again["payment_url"] == link["payment_url"]


def test_rejected_guardian_price_tamper(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="buyer@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.2",
        client_total=Decimal("1.00"),
    )
    assert not created["ok"]
    assert created["error"] == "guardian_denied"


def test_invalid_webhook_signature(commerce: CommerceService) -> None:
    payload = b'{"id":"evt_x","type":"checkout.session.completed"}'
    wh = commerce.handle_stripe_webhook(
        environment="test", payload=payload, signature_header="t=1,v1=bad"
    )
    assert not wh["ok"]
    assert wh["error"] == "invalid_webhook"


def test_webhook_without_signing_secret_fails_closed() -> None:
    store = CommerceStore()
    broker = MapCredentialBroker(
        {
            "test": StripeCredentials(
                secret_key=TEST_STRIPE_SECRET,
                webhook_secret="",
                environment="test",
            )
        }
    )
    svc = CommerceService(
        store=store,
        catalog=CatalogService(LAB_DEMO_CATALOG),
        broker=broker,
        stripe_provider=StripeCheckoutProvider(transport=FakeStripeTransport()),
        guardian=PaymentGuardian(store, GuardianConfig(max_checkout_attempts_per_email_hour=50)),
    )
    payload = b'{"id":"evt_no_secret","type":"checkout.session.completed"}'
    result = svc.handle_stripe_webhook(
        environment="test", payload=payload, signature_header="t=1,v1=deadbeef"
    )
    assert not result["ok"]
    assert result["error"] == "invalid_webhook"


def test_webhook_amount_mismatch_blocks_fulfillment(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="tamper@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.3",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-mismatch",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.3",
    )
    transport: FakeStripeTransport = commerce.stripe.transport  # type: ignore[attr-defined]
    session_id = checkout["checkout_session_id"]
    transport.sessions[session_id]["amount_total"] = 100  # wrong cents

    event = {
        "id": "evt_mismatch",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": session_id,
                "metadata": {"order_id": order_id, "payment_id": checkout["payment_id"]},
            }
        },
    }
    payload = dump_event_for_test(event)
    sig = sign_webhook_for_test(payload, TEST_WEBHOOK_SECRET)
    wh = commerce.handle_stripe_webhook(environment="test", payload=payload, signature_header=sig)
    assert not wh["ok"]
    assert commerce.reconcile_order(order_id, "innerchispa")["fulfilled"] is False


def test_duplicate_webhook_idempotent_single_fulfillment(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="dup@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.4",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-dup",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.4",
    )
    session_id = checkout["checkout_session_id"]
    event = {
        "id": "evt_dup_same",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": session_id,
                "metadata": {"order_id": order_id, "payment_id": checkout["payment_id"]},
            }
        },
    }
    payload = dump_event_for_test(event)
    sig = sign_webhook_for_test(payload, TEST_WEBHOOK_SECRET)
    first = commerce.handle_stripe_webhook(environment="test", payload=payload, signature_header=sig)
    second = commerce.handle_stripe_webhook(environment="test", payload=payload, signature_header=sig)
    assert first["ok"] and first.get("fulfilled")
    assert second.get("duplicate")


def test_cross_tenant_checkout_denied(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="x@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.5",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="pcdoctor",
        environment="test",
        idempotency_key="idem-cross",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.5",
    )
    assert not checkout["ok"]


def test_checkout_idempotency_key(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="idem@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.6",
    )
    order_id = created["order"]["order_id"]
    args = dict(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-same-key",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.6",
    )
    a = commerce.start_stripe_checkout(**args)
    b = commerce.start_stripe_checkout(**args)
    assert a["ok"] and b.get("idempotent")


def test_emergency_stop_blocks_checkout(commerce: CommerceService) -> None:
    commerce.emergency_stop(False)
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="stop@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.7",
    )
    assert not created["ok"]


def test_concurrent_fulfillment_once(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="conc@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.8",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-conc",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.8",
    )
    payment_id = checkout["payment_id"]
    session_id = checkout["checkout_session_id"]

    results: list[dict[str, Any]] = []

    def worker() -> None:
        results.append(
            commerce._finalize_paid_order(order_id, payment_id, session_id, actor="test")  # noqa: SLF001
        )

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    fulfilled = [r for r in results if r.get("fulfilled")]
    assert len(fulfilled) >= 1
    assert commerce.store.fulfillment_exists(order_id)


def test_refund_and_dispute_events(commerce: CommerceService) -> None:
    order_id = "ord_manual"
    with commerce.store.transaction() as conn:
        commerce.store.create_order(
            conn,
            {
                "order_id": order_id,
                "tenant_id": "innerchispa",
                "seller_entity": SellerEntity.INNERCHISPA_LLC.value,
                "currency": "USD",
                "subtotal": "10",
                "tax": "0",
                "total": "10",
                "lines": [],
                "status": "paid",
                "terms_version": "t1",
                "buyer_email": "a@b.c",
                "created_at": "now",
                "updated_at": "now",
            },
        )
    refund = {
        "data": {"object": {"metadata": {"order_id": order_id}}},
    }
    out = commerce._mark_refunded(refund)  # noqa: SLF001
    assert out.get("status") == "refunded"
    dispute = commerce._mark_disputed(refund)  # noqa: SLF001
    assert out.get("order_id") == order_id
    rec = commerce.store.get_order(order_id)
    assert rec and rec["status"] == "disputed"
    kinds = {row["kind"] for row in commerce.list_transactions(order_id=order_id)}
    assert {"refund", "dispute"}.issubset(kinds)


def test_finance_engine_real_decimal_math() -> None:
    eng = FinanceEngine()
    bd = eng.compute(
        gross=d("590"),
        currency="USD",
        schedule=STRIPE_US_CARD_DOMESTIC,
        direct_cost=d("120"),
        sales_commission=d("0"),
        include_radar=True,
    )
    assert bd.contribution_margin < bd.gross_margin
    assert bd.can_execute_transfer is False
    blocked = eng.compute(
        gross=d("100"),
        currency="USD",
        schedule=DATAFAST_UNKNOWN,
        direct_cost=d("10"),
        sales_commission=d("0"),
    )
    assert blocked.warnings


def test_local_providers_disabled() -> None:
    loc = DisabledLocalProviders()
    assert loc.status(loc.PROVIDERS[0])["status"] == "disabled"
    with pytest.raises(NotImplementedError):
        loc.create_checkout(loc.PROVIDERS[0])


def test_sensitive_data_not_in_audit_payload(commerce: CommerceService) -> None:
    commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="audit@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.9",
    )
    row = commerce.store._conn.execute("SELECT context_json FROM guardian_audit ORDER BY id DESC LIMIT 1").fetchone()  # noqa: SLF001
    ctx = json.loads(row[0])
    blob = json.dumps(ctx)
    assert "4242" not in blob
    assert "cvv" not in blob.lower()


def test_stripe_provider_verify_webhook_uses_sdk(broker: MapCredentialBroker) -> None:
    creds = broker.stripe_credentials("test")
    assert creds
    provider = StripeCheckoutProvider(transport=FakeStripeTransport())
    event_body = {"id": "evt_sdk", "type": "ping", "data": {"object": {}}}
    payload = dump_event_for_test(event_body)
    sig = sign_webhook_for_test(payload, creds.webhook_secret)
    parsed = provider.verify_webhook(creds, payload, sig)
    assert parsed["id"] == "evt_sdk"


def test_checkout_provider_failure_retry_same_idempotency_key(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="retry-checkout@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.31",
    )
    order_id = created["order"]["order_id"]
    transport: FakeStripeTransport = commerce.stripe.transport  # type: ignore[attr-defined]
    transport.fail_next_checkout = True
    args = dict(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-provider-failure",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.31",
    )
    first = commerce.start_stripe_checkout(**args)
    assert not first["ok"]
    assert first["retryable"] is True
    failed = commerce.store.get_payment(first["payment_id"])
    assert failed and failed["status"] == "failed"

    second = commerce.start_stripe_checkout(**args)
    assert second["ok"]
    assert second["payment_id"] == first["payment_id"]
    assert second["checkout_session_id"]
    assert len(transport.checkout_idempotency_keys) == 2
    assert transport.checkout_idempotency_keys[0] == transport.checkout_idempotency_keys[1]

    third = commerce.start_stripe_checkout(**args)
    assert third["ok"] and third["idempotent"] is True
    assert third["checkout_session_id"] == second["checkout_session_id"]
    assert len(transport.checkout_idempotency_keys) == 2


def test_payment_link_provider_failure_retry_single_delivery(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="retry-link@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.32",
    )
    order_id = created["order"]["order_id"]
    transport: FakeStripeTransport = commerce.stripe.transport  # type: ignore[attr-defined]
    transport.fail_next_payment_link = True
    args = dict(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-link-provider-failure",
        client_ip="10.0.0.32",
    )
    first = commerce.start_stripe_payment_link(**args)
    assert not first["ok"] and first["retryable"] is True
    second = commerce.start_stripe_payment_link(**args)
    assert second["ok"] and second["payment_id"] == first["payment_id"]
    assert second["payment_url"].startswith("https://pay.stripe.test/")
    assert len(transport.payment_link_idempotency_keys) == 2
    assert transport.payment_link_idempotency_keys[0] == transport.payment_link_idempotency_keys[1]

    pending = [
        p
        for p in commerce.list_pending_payment_deliveries()
        if p["payment_id"] == second["payment_id"]
    ]
    assert len(pending) == 1
    third = commerce.start_stripe_payment_link(**args)
    assert third["ok"] and third["idempotent"] is True
    assert third["payment_url"] == second["payment_url"]
    pending_after = [
        p
        for p in commerce.list_pending_payment_deliveries()
        if p["payment_id"] == second["payment_id"]
    ]
    assert len(pending_after) == 1


def test_idempotency_key_conflict_across_orders(commerce: CommerceService) -> None:
    first_order = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="idem-order-1@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.33",
    )["order"]["order_id"]
    second_order = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="idem-order-2@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.34",
    )["order"]["order_id"]
    base = dict(
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="shared-client-key",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.33",
    )
    first = commerce.start_stripe_checkout(order_id=first_order, **base)
    assert first["ok"]
    second = commerce.start_stripe_checkout(order_id=second_order, **base)
    assert not second["ok"]
    assert second["error"] == "idempotency_key_conflict"


def test_checkout_idempotency_insert_race_recovers_existing_payment(
    commerce: CommerceService, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="race@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.43",
    )
    order_id = created["order"]["order_id"]
    scoped_key = f"{SellerEntity.INNERCHISPA_LLC.value}|innerchispa|test|idem-race"
    existing_payment_id = "pay_race_existing"
    with commerce.store.transaction() as conn:
        commerce.store.create_payment(
            conn,
            {
                "payment_id": existing_payment_id,
                "order_id": order_id,
                "provider": "stripe",
                "environment": "test",
                "status": "created",
                "expected_amount": str(created["order"]["total"]),
                "expected_currency": created["order"]["currency"],
                "idempotency_key": scoped_key,
                "created_at": "2026-12-16T00:00:00+00:00",
                "updated_at": "2026-12-16T00:00:00+00:00",
            },
        )
    original_lookup = commerce.store.get_payment_by_idempotency
    calls = {"count": 0}

    def first_lookup_misses(_key: str) -> dict[str, Any] | None:
        calls["count"] += 1
        if calls["count"] == 1:
            return None
        return original_lookup(_key)

    monkeypatch.setattr(commerce.store, "get_payment_by_idempotency", first_lookup_misses)
    result = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-race",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.43",
    )
    assert result["ok"]
    assert result["payment_id"] == existing_payment_id
    count = commerce.store._conn.execute(  # noqa: SLF001
        "SELECT COUNT(*) FROM commercial_payments WHERE idempotency_key=?", (scoped_key,)
    ).fetchone()[0]
    assert count == 1


def test_webhook_transient_failure_is_retried(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="retry-webhook@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.35",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-webhook-retry",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.35",
    )
    event = {
        "id": "evt_transient_retry",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": checkout["checkout_session_id"],
                "metadata": {
                    "order_id": order_id,
                    "payment_id": checkout["payment_id"],
                },
            }
        },
    }
    payload = dump_event_for_test(event)
    sig = sign_webhook_for_test(payload, TEST_WEBHOOK_SECRET)
    transport: FakeStripeTransport = commerce.stripe.transport  # type: ignore[attr-defined]
    transport.fail_next_retrieve = True

    first = commerce.handle_stripe_webhook(environment="test", payload=payload, signature_header=sig)
    assert not first["ok"] and first["retryable"] is True
    stored = commerce.store.get_webhook_event("evt_transient_retry")
    assert stored and stored["outcome"] == "retryable"
    assert commerce.reconcile_order(order_id, "innerchispa")["fulfilled"] is False

    second = commerce.handle_stripe_webhook(environment="test", payload=payload, signature_header=sig)
    assert second["ok"] and second["fulfilled"] is True
    stored = commerce.store.get_webhook_event("evt_transient_retry")
    assert stored and stored["outcome"] == "processed"
    assert commerce.reconcile_order(order_id, "innerchispa")["status"] == "fulfilled"

    third = commerce.handle_stripe_webhook(environment="test", payload=payload, signature_header=sig)
    assert third["ok"] and third["duplicate"] is True
    count = commerce.store._conn.execute(  # noqa: SLF001
        "SELECT COUNT(*) FROM fulfillments WHERE order_id=?", (order_id,)
    ).fetchone()[0]
    assert count == 1


def test_webhook_same_event_id_different_payload_rejected(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="payload-conflict@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.36",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-payload-conflict",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.36",
    )
    event = {
        "id": "evt_payload_conflict",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": checkout["checkout_session_id"],
                "metadata": {
                    "order_id": order_id,
                    "payment_id": checkout["payment_id"],
                },
            }
        },
    }
    payload = dump_event_for_test(event)
    sig = sign_webhook_for_test(payload, TEST_WEBHOOK_SECRET)
    first = commerce.handle_stripe_webhook(environment="test", payload=payload, signature_header=sig)
    assert first["ok"]

    changed = dict(event)
    changed["type"] = "checkout.session.expired"
    changed_payload = dump_event_for_test(changed)
    changed_sig = sign_webhook_for_test(changed_payload, TEST_WEBHOOK_SECRET)
    second = commerce.handle_stripe_webhook(
        environment="test", payload=changed_payload, signature_header=changed_sig
    )
    assert not second["ok"]
    assert second["error"] == "webhook_payload_mismatch"


def test_webhook_async_payment_completed_then_succeeded(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="async-success@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.37",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-async-success",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.37",
    )
    transport: FakeStripeTransport = commerce.stripe.transport  # type: ignore[attr-defined]
    transport.sessions[checkout["checkout_session_id"]]["payment_status"] = "unpaid"
    session_ref = {
        "id": checkout["checkout_session_id"],
        "metadata": {"order_id": order_id, "payment_id": checkout["payment_id"]},
    }
    completed = {
        "id": "evt_async_completed",
        "type": "checkout.session.completed",
        "data": {"object": session_ref},
    }
    completed_payload = dump_event_for_test(completed)
    completed_sig = sign_webhook_for_test(completed_payload, TEST_WEBHOOK_SECRET)
    first = commerce.handle_stripe_webhook(
        environment="test", payload=completed_payload, signature_header=completed_sig
    )
    assert not first["ok"] and first.get("pending") is True
    assert commerce.reconcile_order(order_id, "innerchispa")["fulfilled"] is False
    assert commerce.store.get_webhook_event("evt_async_completed")["outcome"] == "pending_async"
    duplicate = commerce.handle_stripe_webhook(
        environment="test", payload=completed_payload, signature_header=completed_sig
    )
    assert duplicate["ok"] and duplicate["duplicate"] is True and duplicate.get("pending") is True

    transport.sessions[checkout["checkout_session_id"]]["payment_status"] = "paid"
    succeeded = {
        "id": "evt_async_succeeded",
        "type": "checkout.session.async_payment_succeeded",
        "data": {"object": session_ref},
    }
    succeeded_payload = dump_event_for_test(succeeded)
    succeeded_sig = sign_webhook_for_test(succeeded_payload, TEST_WEBHOOK_SECRET)
    second = commerce.handle_stripe_webhook(
        environment="test", payload=succeeded_payload, signature_header=succeeded_sig
    )
    assert second["ok"] and second["fulfilled"] is True
    assert commerce.reconcile_order(order_id, "innerchispa")["status"] == "fulfilled"

    late_failure = {
        "id": "evt_async_late_failure",
        "type": "checkout.session.async_payment_failed",
        "data": {"object": session_ref},
    }
    failure_payload = dump_event_for_test(late_failure)
    failure_sig = sign_webhook_for_test(failure_payload, TEST_WEBHOOK_SECRET)
    late = commerce.handle_stripe_webhook(
        environment="test", payload=failure_payload, signature_header=failure_sig
    )
    assert late["ok"] and late["ignored"] is True
    assert commerce.reconcile_order(order_id, "innerchispa")["status"] == "fulfilled"


def test_webhook_async_payment_failed_marks_payment_failed(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="async-failed@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.38",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-async-failed",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.38",
    )
    failed = {
        "id": "evt_async_failed",
        "type": "checkout.session.async_payment_failed",
        "data": {
            "object": {
                "id": checkout["checkout_session_id"],
                "metadata": {"order_id": order_id, "payment_id": checkout["payment_id"]},
            }
        },
    }
    payload = dump_event_for_test(failed)
    sig = sign_webhook_for_test(payload, TEST_WEBHOOK_SECRET)
    result = commerce.handle_stripe_webhook(environment="test", payload=payload, signature_header=sig)
    assert result["ok"] and result["status"] == "failed"
    payment = commerce.store.get_payment(checkout["payment_id"])
    assert payment and payment["status"] == "failed"
    rec = commerce.reconcile_order(order_id, "innerchispa")
    assert rec and rec["status"] == "pending_payment" and rec["fulfilled"] is False


def test_stripe_provider_propagates_metadata_to_payment_intent(
    commerce: CommerceService,
) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="metadata@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.39",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-metadata-checkout",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.39",
    )
    assert checkout["ok"]
    transport: FakeStripeTransport = commerce.stripe.transport  # type: ignore[attr-defined]
    assert transport.last_checkout_params is not None
    pi_meta = transport.last_checkout_params["payment_intent_data"]["metadata"]
    assert pi_meta["order_id"] == order_id
    assert pi_meta["payment_id"] == checkout["payment_id"]
    assert pi_meta["tenant_id"] == "innerchispa"
    assert pi_meta["seller_entity"] == SellerEntity.INNERCHISPA_LLC.value

    second_order = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="metadata-link@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.40",
    )["order"]["order_id"]
    link = commerce.start_stripe_payment_link(
        order_id=second_order,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-metadata-link",
        client_ip="10.0.0.40",
    )
    assert link["ok"]
    assert transport.last_payment_link_params is not None
    link_pi_meta = transport.last_payment_link_params["payment_intent_data"]["metadata"]
    assert link_pi_meta["order_id"] == second_order
    assert link_pi_meta["payment_id"] == link["payment_id"]
    assert link_pi_meta["payment_channel"] == "payment_link"


def test_refund_and_dispute_resolve_via_payment_intent_metadata(
    commerce: CommerceService,
) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="refund-pi@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.41",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-refund-pi",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.41",
    )
    commerce._finalize_paid_order(  # noqa: SLF001
        order_id, checkout["payment_id"], checkout["checkout_session_id"], actor="test"
    )
    transport: FakeStripeTransport = commerce.stripe.transport  # type: ignore[attr-defined]
    transport.payment_intents["pi_test_refund_dispute"] = {
        "id": "pi_test_refund_dispute",
        "metadata": {"order_id": order_id, "payment_id": checkout["payment_id"]},
    }

    refund = {
        "id": "evt_refund_via_pi",
        "type": "charge.refunded",
        "data": {"object": {"id": "ch_test_refund", "payment_intent": "pi_test_refund_dispute"}},
    }
    payload = dump_event_for_test(refund)
    sig = sign_webhook_for_test(payload, TEST_WEBHOOK_SECRET)
    refunded = commerce.handle_stripe_webhook(
        environment="test", payload=payload, signature_header=sig
    )
    assert refunded["ok"] and refunded["status"] == "refunded"
    order = commerce.store.get_order(order_id)
    payment = commerce.store.get_payment(checkout["payment_id"])
    assert order and order["status"] == "refunded"
    assert payment and payment["status"] == "refunded"

    dispute = {
        "id": "evt_dispute_via_pi",
        "type": "charge.dispute.created",
        "data": {
            "object": {
                "id": "dp_test_dispute",
                "payment_intent": "pi_test_refund_dispute",
            }
        },
    }
    dispute_payload = dump_event_for_test(dispute)
    dispute_sig = sign_webhook_for_test(dispute_payload, TEST_WEBHOOK_SECRET)
    disputed = commerce.handle_stripe_webhook(
        environment="test", payload=dispute_payload, signature_header=dispute_sig
    )
    assert disputed["ok"] and disputed["status"] == "disputed"
    order = commerce.store.get_order(order_id)
    payment = commerce.store.get_payment(checkout["payment_id"])
    assert order and order["status"] == "disputed"
    assert payment and payment["status"] == "disputed"
    evidence_count = commerce.store._conn.execute(  # noqa: SLF001
        "SELECT COUNT(*) FROM chargeback_evidence WHERE order_id=?", (order_id,)
    ).fetchone()[0]
    assert evidence_count == 1


def test_webhook_currency_mismatch_blocks_fulfillment(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="currency@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.42",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-currency-mismatch",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.42",
    )
    transport: FakeStripeTransport = commerce.stripe.transport  # type: ignore[attr-defined]
    transport.sessions[checkout["checkout_session_id"]]["currency"] = "EUR"
    event = {
        "id": "evt_currency_mismatch",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": checkout["checkout_session_id"],
                "metadata": {
                    "order_id": order_id,
                    "payment_id": checkout["payment_id"],
                },
            }
        },
    }
    payload = dump_event_for_test(event)
    sig = sign_webhook_for_test(payload, TEST_WEBHOOK_SECRET)
    result = commerce.handle_stripe_webhook(
        environment="test", payload=payload, signature_header=sig
    )
    assert not result["ok"] and result["error"] == "currency_mismatch"
    assert commerce.reconcile_order(order_id, "innerchispa")["fulfilled"] is False


def test_monthly_offer_allows_stripe_test_subscription(commerce: CommerceService) -> None:
    item = commerce.catalog.get("SKU-CONNECT-BIZ")
    assert item is not None
    revision = save_offer(
        commerce.store,
        item,
        OfferEdit(
            revision=0,
            title="InnerOS Connect Business mensual",
            unit_price=Decimal("79.00"),
            billing_kind="monthly",
            publish=True,
            quote=False,
            order=True,
            stripe_test=True,
            stripe_live=False,
            channels=["innerchispa"],
            includes=["Suscripción mensual de prueba"],
            reason="Validar suscripción Stripe en sandbox",
        ),
    )
    assert revision == 1
    effective = commerce.catalog.get_for_tenant("SKU-CONNECT-BIZ", "storefront")
    assert effective is not None
    assert effective.billing_kind == "monthly"
    assert effective.subscription_interval == "month"
    assert effective.checkout_enabled is True


def test_mixed_billing_modes_rejected(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=[
            {"sku": "SKU-WEB-LAUNCH", "quantity": 1},
            {"sku": "SKU-CONNECT-BIZ", "quantity": 1},
        ],
        buyer_email="mixed-billing@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.44",
    )
    assert created["ok"]
    result = commerce.start_stripe_checkout(
        order_id=created["order"]["order_id"],
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-mixed-billing",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.44",
    )
    assert not result["ok"]
    assert result["error"] == "mixed_billing_modes_not_supported"


def test_subscription_checkout_and_invoice_lifecycle(commerce: CommerceService) -> None:
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="storefront",
        lines=[{"sku": "SKU-CONNECT-BIZ", "quantity": 1}],
        buyer_email="subscription@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.45",
        order_intent="checkout",
    )
    assert created["ok"]
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="storefront",
        environment="test",
        idempotency_key="idem-subscription-1",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.45",
    )
    assert checkout["ok"]
    assert checkout["billing_mode"] == "subscription"
    assert checkout["recurring_interval"] == "month"
    transport: FakeStripeTransport = commerce.stripe.transport  # type: ignore[attr-defined]
    assert transport.last_checkout_params is not None
    params = transport.last_checkout_params
    assert params["mode"] == "subscription"
    assert params["line_items"][0]["price_data"]["recurring"] == {"interval": "month"}
    assert params["subscription_data"]["metadata"]["order_id"] == order_id
    assert "payment_intent_data" not in params
    session = transport.sessions[checkout["checkout_session_id"]]
    subscription_id = session["subscription"]
    assert subscription_id.startswith("sub_test_")

    completed = {
        "id": "evt_sub_checkout_completed",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": checkout["checkout_session_id"],
                "metadata": {
                    "order_id": order_id,
                    "payment_id": checkout["payment_id"],
                },
            }
        },
    }
    payload = dump_event_for_test(completed)
    sig = sign_webhook_for_test(payload, TEST_WEBHOOK_SECRET)
    result = commerce.handle_stripe_webhook(
        environment="test", payload=payload, signature_header=sig
    )
    assert result["ok"] and result["fulfilled"]
    assert result["subscription_id"] == subscription_id
    sub = commerce.store.get_subscription(subscription_id)
    assert sub and sub["status"] == "active"
    assert sub["interval"] == "month" and sub["amount"] == "49.00"
    assert sub["environment"] == "test"
    entitlements = commerce.store.list_entitlements("innerchispa")
    assert any(e["order_id"] == order_id and e["status"] == "active" for e in entitlements)
    assert not commerce.store.list_entitlements("storefront")

    period_end = 1797500000 + 2592000
    invoice_paid = {
        "id": "evt_invoice_paid_1",
        "type": "invoice.paid",
        "data": {
            "object": {
                "id": "in_test_1",
                "subscription": subscription_id,
                "customer": "cus_test_subscription",
                "amount_paid": 4900,
                "amount_due": 4900,
                "currency": "usd",
                "billing_reason": "subscription_create",
                "lines": {"data": [{"period": {"start": 1797500000, "end": period_end}}]},
            }
        },
    }
    inv_payload = dump_event_for_test(invoice_paid)
    inv_sig = sign_webhook_for_test(inv_payload, TEST_WEBHOOK_SECRET)
    paid = commerce.handle_stripe_webhook(
        environment="test", payload=inv_payload, signature_header=inv_sig
    )
    assert paid["ok"] and paid["status"] == "active"
    assert paid["amount"] == "49.00"
    duplicate_paid = commerce.handle_stripe_webhook(
        environment="test", payload=inv_payload, signature_header=inv_sig
    )
    assert duplicate_paid["ok"] and duplicate_paid["duplicate"] is True
    sub = commerce.store.get_subscription(subscription_id)
    assert sub and sub["current_period_end"] is not None

    failed = {
        "id": "evt_invoice_failed_1",
        "type": "invoice.payment_failed",
        "data": {
            "object": {
                "id": "in_test_2",
                "subscription": subscription_id,
                "customer": "cus_test_subscription",
                "amount_due": 4900,
                "currency": "usd",
                "billing_reason": "subscription_cycle",
                "attempt_count": 1,
            }
        },
    }
    failed_payload = dump_event_for_test(failed)
    failed_sig = sign_webhook_for_test(failed_payload, TEST_WEBHOOK_SECRET)
    past_due = commerce.handle_stripe_webhook(
        environment="test", payload=failed_payload, signature_header=failed_sig
    )
    assert past_due["ok"] and past_due["status"] == "past_due"
    sub = commerce.store.get_subscription(subscription_id)
    assert sub and sub["status"] == "past_due"
    ent_row = commerce.store._conn.execute(  # noqa: SLF001
        "SELECT status FROM commerce_entitlements WHERE order_id=?", (order_id,)
    ).fetchone()
    assert ent_row and ent_row["status"] == "active"

    deleted = {
        "id": "evt_subscription_deleted_1",
        "type": "customer.subscription.deleted",
        "data": {
            "object": {
                "id": subscription_id,
                "object": "subscription",
                "status": "canceled",
                "cancel_at_period_end": False,
                "customer": "cus_test_subscription",
                "items": {"data": [{"current_period_end": period_end}]},
            }
        },
    }
    deleted_payload = dump_event_for_test(deleted)
    deleted_sig = sign_webhook_for_test(deleted_payload, TEST_WEBHOOK_SECRET)
    canceled = commerce.handle_stripe_webhook(
        environment="test", payload=deleted_payload, signature_header=deleted_sig
    )
    assert canceled["ok"] and canceled["status"] == "canceled"
    sub = commerce.store.get_subscription(subscription_id)
    assert sub and sub["status"] == "canceled"
    ent_row = commerce.store._conn.execute(  # noqa: SLF001
        "SELECT status FROM commerce_entitlements WHERE order_id=?", (order_id,)
    ).fetchone()
    assert ent_row and ent_row["status"] == "cancelled"
    ledger = commerce.list_transactions(order_id=order_id)
    kinds = [row["kind"] for row in ledger]
    assert kinds.count("invoice_paid") == 1
    assert "subscription_started" in kinds
    assert "invoice_payment_failed" in kinds
    assert "subscription_deleted" in kinds
    assert any(
        row["kind"] == "invoice_paid" and row["amount"] == "49.00" for row in ledger
    )


def test_real_stripe_transport_isolates_credentials_per_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, str | None]] = []

    class _Sessions:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

        def create(self, params: dict[str, Any], options: dict[str, Any] | None = None) -> dict[str, Any]:
            calls.append(("checkout", self.api_key, (options or {}).get("idempotency_key")))
            return {"id": "cs_isolated", "url": "https://checkout.stripe.test/cs_isolated"}

        def retrieve(self, session_id: str) -> dict[str, Any]:
            calls.append(("retrieve", self.api_key, session_id))
            return {"id": session_id}

    class _PaymentIntents:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

        def retrieve(self, payment_intent_id: str) -> dict[str, Any]:
            calls.append(("payment_intent", self.api_key, payment_intent_id))
            return {"id": payment_intent_id}

    class _PaymentLinks:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

        def create(self, params: dict[str, Any], options: dict[str, Any] | None = None) -> dict[str, Any]:
            calls.append(("payment_link", self.api_key, (options or {}).get("idempotency_key")))
            return {"id": "plink_isolated", "url": "https://pay.stripe.test/plink_isolated"}

    class _Client:
        def __init__(self, api_key: str) -> None:
            self.checkout = SimpleNamespace(sessions=_Sessions(api_key))
            self.payment_links = _PaymentLinks(api_key)
            self.payment_intents = _PaymentIntents(api_key)

    monkeypatch.setattr(stripe, "api_key", "global-sentinel")
    transport = RealStripeTransport(client_factory=_Client)
    test_creds = StripeCredentials(
        secret_key="sk_test_isolated_a", webhook_secret="whsec_a", environment="test"
    )
    live_creds = StripeCredentials(
        secret_key="sk_live_isolated_b", webhook_secret="whsec_b", environment="live"
    )
    checkout = transport.create_checkout_session(
        test_creds, {"mode": "payment"}, idempotency_key="idem-test"
    )
    assert checkout["id"] == "cs_isolated"
    link = transport.create_payment_link(
        live_creds, {"line_items": []}, idempotency_key="idem-live"
    )
    assert link["id"] == "plink_isolated"
    retrieved = transport.retrieve_checkout_session(test_creds, "cs_isolated")
    assert retrieved["id"] == "cs_isolated"
    intent = transport.retrieve_payment_intent(test_creds, "pi_isolated")
    assert intent["id"] == "pi_isolated"
    assert calls == [
        ("checkout", "sk_test_isolated_a", "idem-test"),
        ("payment_link", "sk_live_isolated_b", "idem-live"),
        ("retrieve", "sk_test_isolated_a", "cs_isolated"),
        ("payment_intent", "sk_test_isolated_a", "pi_isolated"),
    ]
    assert stripe.api_key == "global-sentinel"
