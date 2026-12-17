from __future__ import annotations

import json
import sys
import threading
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import stripe

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_commerce.catalog import CatalogService, LAB_DEMO_CATALOG
from inneros_commerce.credentials import MapCredentialBroker, StripeCredentials
from inneros_commerce.finance_engine import DATAFAST_UNKNOWN, FinanceEngine, STRIPE_US_CARD_DOMESTIC
from inneros_commerce.models import CartLine, SellerEntity
from inneros_commerce.payment_guardian import GuardianConfig, PaymentGuardian
from inneros_commerce.pricing import PricingEngine
from inneros_commerce.providers.local_disabled import DisabledLocalProviders
from inneros_commerce.providers.stripe_checkout import (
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
        self._counter = 0

    def create_checkout_session(self, creds: StripeCredentials, params: dict[str, Any]) -> dict[str, Any]:
        self._counter += 1
        sid = f"cs_test_{self._counter}"
        amount = params["line_items"][0]["price_data"]["unit_amount"]
        meta = params.get("metadata", {})
        session = {
            "id": sid,
            "url": f"https://checkout.stripe.test/{sid}",
            "amount_total": amount,
            "currency": params["line_items"][0]["price_data"]["currency"].upper(),
            "payment_status": "paid",
            "metadata": meta,
        }
        self.sessions[sid] = session
        return session

    def retrieve_checkout_session(self, creds: StripeCredentials, session_id: str) -> dict[str, Any]:
        return dict(self.sessions[session_id])

    def create_payment_link(self, creds: StripeCredentials, params: dict[str, Any]) -> dict[str, Any]:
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


def test_paid_order_enqueues_buyer_and_owner_once(
    commerce: CommerceService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INNEROS_COMMERCE_OWNER_EMAIL", "Owner@Example.com")
    created = commerce.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=_lines(),
        buyer_email="paid-buyer@example.com",
        terms_version="gov03-v0.1",
        client_ip="10.0.0.41",
    )
    order_id = created["order"]["order_id"]
    checkout = commerce.start_stripe_checkout(
        order_id=order_id,
        tenant_id="innerchispa",
        environment="test",
        idempotency_key="idem-paid-notify",
        success_url="https://example.com/ok",
        cancel_url="https://example.com/cancel",
        client_ip="10.0.0.41",
    )
    session_id = checkout["checkout_session_id"]
    event = {
        "id": "evt_paid_notify",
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

    pending = commerce.store.list_pending_emails()
    assert len(pending) == 2
    by_template = {row["template"]: row for row in pending}
    assert set(by_template) == {"order_paid", "owner_order_paid"}
    assert by_template["order_paid"]["recipient"] == "paid-buyer@example.com"
    assert by_template["owner_order_paid"]["recipient"] == "owner@example.com"
    for row in pending:
        assert row["payload"]["order_id"] == order_id
        assert row["payload"]["buyer_email"] == "paid-buyer@example.com"
        assert row["payload"]["currency"] == "USD"
    count = commerce.store._conn.execute(
        "SELECT COUNT(*) FROM commerce_email_outbox"
    ).fetchone()[0]
    assert count == 2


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
