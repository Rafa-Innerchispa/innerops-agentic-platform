"""P0 security: admin gates, tenant allowlist, catalog modes, order access tokens."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_commerce.api import set_service
from inneros_commerce.catalog import CatalogService, LAB_DEMO_CATALOG
from inneros_commerce.credentials import MapCredentialBroker, StripeCredentials
from inneros_commerce.payment_guardian import GuardianConfig, PaymentGuardian
from inneros_commerce.providers.stripe_checkout import StripeCheckoutProvider
from inneros_commerce.service import CommerceService
from inneros_commerce.staging_app import app
from inneros_commerce.store import CommerceStore
from test_commerce_secure_payment import FakeStripeTransport, TEST_STRIPE_SECRET, TEST_WEBHOOK_SECRET


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("INNEROS_COMMERCE_ADMIN_TOKEN", "admin-test-token")
    monkeypatch.setenv("INNEROS_COMMERCE_OPS_TOKEN", "ops-test-token")
    monkeypatch.setenv("INNEROS_COMMERCE_ORDER_SECRET", "order-test-secret")
    monkeypatch.setenv("INNEROS_COMMERCE_PUBLIC_TENANTS", "innerchispa,storefront")
    broker = MapCredentialBroker(
        {
            "test": StripeCredentials(
                secret_key=TEST_STRIPE_SECRET,
                webhook_secret=TEST_WEBHOOK_SECRET,
                environment="test",
            )
        }
    )
    svc = CommerceService(
        store=CommerceStore(),
        catalog=CatalogService(LAB_DEMO_CATALOG),
        broker=broker,
        stripe_provider=StripeCheckoutProvider(transport=FakeStripeTransport()),
        guardian=PaymentGuardian(CommerceStore(), GuardianConfig(max_checkout_attempts_per_email_hour=50)),
        use_owner_vault=False,
    )
    set_service(svc)
    return TestClient(app)


def test_catalog_full_requires_admin(client: TestClient) -> None:
    resp = client.get("/api/commerce/catalog/ent_innerchispa", params={"public_only": False})
    assert resp.status_code == 403


def test_emergency_stop_requires_admin(client: TestClient) -> None:
    assert client.post("/api/commerce/admin/emergency-stop", params={"enabled": False}).status_code == 401
    ok = client.post(
        "/api/commerce/admin/emergency-stop",
        params={"enabled": True},
        headers={"X-InnerOS-Commerce-Admin": "admin-test-token"},
    )
    assert ok.status_code == 200


def test_order_requires_token_or_admin(client: TestClient) -> None:
    created = client.post(
        "/api/commerce/orders",
        json={
            "seller_entity": "ent_innerchispa",
            "tenant_id": "innerchispa",
            "lines": [{"sku": "SKU-WEB-LAUNCH", "quantity": 1}],
            "buyer_email": "buyer@example.com",
            "terms_version": "gov03-v0.1",
        },
    )
    assert created.status_code == 200
    body = created.json()
    order_id = body["order"]["order_id"]
    token = body["order_access_token"]
    assert token
    denied = client.get(f"/api/commerce/orders/{order_id}", params={"tenant_id": "innerchispa"})
    assert denied.status_code == 404
    allowed = client.get(
        f"/api/commerce/orders/{order_id}",
        params={"tenant_id": "innerchispa"},
        headers={"X-Commerce-Order-Token": token},
    )
    assert allowed.status_code == 200


def test_stripe_checkout_requires_order_token(client: TestClient) -> None:
    created = client.post(
        "/api/commerce/orders",
        json={
            "seller_entity": "ent_innerchispa",
            "tenant_id": "innerchispa",
            "lines": [{"sku": "SKU-WEB-LAUNCH", "quantity": 1}],
            "buyer_email": "buyer@example.com",
            "terms_version": "gov03-v0.1",
        },
    )
    assert created.status_code == 200
    order_id = created.json()["order"]["order_id"]
    denied = client.post(
        "/api/commerce/stripe/checkout",
        json={
            "order_id": order_id,
            "tenant_id": "innerchispa",
            "environment": "test",
            "idempotency_key": "rbac-1",
            "success_url": "https://example.com/success",
            "cancel_url": "https://example.com/cancel",
        },
    )
    assert denied.status_code == 403


def test_reject_arbitrary_tenant(client: TestClient) -> None:
    resp = client.post(
        "/api/commerce/orders",
        json={
            "seller_entity": "ent_innerchispa",
            "tenant_id": "evil-tenant",
            "lines": [{"sku": "SKU-WEB-LAUNCH", "quantity": 1}],
            "buyer_email": "buyer@example.com",
            "terms_version": "gov03-v0.1",
        },
    )
    assert resp.status_code == 403