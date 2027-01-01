"""HTTP contract: order → Stripe checkout → webhook → reconcile (in-process staging app)."""
from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_commerce.api import set_service
from inneros_commerce.catalog import CatalogService, LAB_DEMO_CATALOG
from inneros_commerce.credentials import MapCredentialBroker, StripeCredentials
from inneros_commerce.models import SellerEntity
from inneros_commerce.payment_guardian import GuardianConfig, PaymentGuardian
from inneros_commerce.providers.stripe_checkout import (
    StripeCheckoutProvider,
    dump_event_for_test,
    sign_webhook_for_test,
)
from inneros_commerce.service import CommerceService
from inneros_commerce.staging_app import app
from inneros_commerce.store import CommerceStore
from test_commerce_secure_payment import FakeStripeTransport, TEST_STRIPE_SECRET, TEST_WEBHOOK_SECRET

from fastapi.testclient import TestClient


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("INNEROS_COMMERCE_ORDER_SECRET", "order-test-secret")
    monkeypatch.setenv("INNEROS_COMMERCE_ADMIN_TOKEN", "order-test-secret")
    monkeypatch.setenv("INNEROS_COMMERCE_PUBLIC_TENANTS", "innerchispa,storefront,buyer_self_service")
    broker = MapCredentialBroker(
        {
            "test": StripeCredentials(
                secret_key=TEST_STRIPE_SECRET,
                webhook_secret=TEST_WEBHOOK_SECRET,
                environment="test",
            )
        }
    )
    transport = FakeStripeTransport()
    store = CommerceStore()
    svc = CommerceService(
        store=store,
        catalog=CatalogService(LAB_DEMO_CATALOG),
        broker=broker,
        stripe_provider=StripeCheckoutProvider(transport=transport),
        guardian=PaymentGuardian(store, GuardianConfig(max_checkout_attempts_per_email_hour=50)),
        use_owner_vault=False,
    )
    set_service(svc)
    return TestClient(app)


def _stripe_e2e(client: TestClient) -> dict[str, Any]:
    order_resp = client.post(
        "/api/commerce/orders",
        json={
            "seller_entity": "ent_innerchispa",
            "tenant_id": "innerchispa",
            "lines": [{"sku": "SKU-WEB-LAUNCH", "quantity": 1}],
            "buyer_email": "http-e2e@example.com",
            "terms_version": "gov03-v0.1",
        },
    )
    assert order_resp.status_code == 200, order_resp.text
    order_body = order_resp.json()
    order_id = order_body["order"]["order_id"]
    order_token = order_body["order_access_token"]

    checkout = client.post(
        "/api/commerce/stripe/checkout",
        json={
            "order_id": order_id,
            "tenant_id": "innerchispa",
            "environment": "test",
            "idempotency_key": "http-e2e-1",
            "success_url": "https://example.com/success",
            "cancel_url": "https://example.com/cancel",
        },
        headers={"X-Commerce-Order-Token": order_token},
    )
    assert checkout.status_code == 200, checkout.text
    body = checkout.json()
    session_id = body["checkout_session_id"]
    payment_id = body["payment_id"]

    event = {
        "id": "evt_http_e2e",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": session_id,
                "metadata": {"order_id": order_id, "payment_id": payment_id},
            }
        },
    }
    payload = dump_event_for_test(event)
    sig = sign_webhook_for_test(payload, TEST_WEBHOOK_SECRET)
    wh = client.post(
        "/api/commerce/stripe/webhook/test",
        content=payload,
        headers={"Stripe-Signature": sig, "Content-Type": "application/json"},
    )
    assert wh.status_code == 200, wh.text
    assert wh.json().get("fulfilled") is True

    rec = client.get(
        f"/api/commerce/orders/{order_id}",
        params={"tenant_id": "innerchispa"},
        headers={"X-Commerce-Order-Token": order_token},
    )
    assert rec.status_code == 200
    assert rec.json()["status"] == "fulfilled"
    ent = client.get(
        "/api/commerce/entitlements",
        params={"tenant_id": "innerchispa"},
        headers={"X-InnerOS-Commerce-Admin": "order-test-secret"},
    )
    assert ent.status_code == 200
    assert len(ent.json()["items"]) >= 1
    return {"order_id": order_id}


def test_http_stripe_sandbox_flow(client: TestClient) -> None:
    _stripe_e2e(client)


def test_http_price_tamper_rejected(client: TestClient) -> None:
    r = client.post(
        "/api/commerce/orders",
        json={
            "seller_entity": "ent_innerchispa",
            "tenant_id": "innerchispa",
            "lines": [{"sku": "SKU-WEB-LAUNCH", "quantity": 1}],
            "buyer_email": "tamper@example.com",
            "terms_version": "gov03-v0.1",
            "client_total": "1.00",
        },
    )
    assert r.status_code == 403


def test_http_catalog_authoritative_price(client: TestClient) -> None:
    cat = client.get(
        "/api/commerce/catalog/ent_innerchispa",
        params={"public_only": False},
        headers={"X-InnerOS-Commerce-Admin": "order-test-secret"},
    )
    assert cat.status_code == 200
    items = {i["sku"]: i for i in cat.json()["items"]}
    assert Decimal(items["SKU-WEB-LAUNCH"]["unit_price"]) == Decimal("590.00")


def test_http_storefront_catalog_mode(client: TestClient) -> None:
    cat = client.get(
        "/api/commerce/catalog/ent_innerchispa",
        params={"storefront": True},
    )
    assert cat.status_code == 200
    body = cat.json()
    assert body["mode"] == "storefront"
    # LAB_DEMO SKUs are INTERNAL — storefront list may be empty in HTTP fixture
    assert isinstance(body["items"], list)