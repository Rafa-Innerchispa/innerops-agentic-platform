"""Receipt reads use persisted payment evidence, never browser redirect flags."""
import json
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from inneros_commerce.api import router, set_service
from inneros_commerce.catalog import CatalogService
from inneros_commerce.credentials import MapCredentialBroker
from inneros_commerce.models import SellerEntity, PaymentStatus, OrderStatus
from inneros_commerce.service import CommerceService, _now
from inneros_commerce.store import CommerceStore
from inneros_commerce.stripe_receipts import checkout_return_url


@pytest.fixture
def receipt_client(tmp_path, monkeypatch):
    monkeypatch.delenv("INNEROS_COMMERCE_MANAGED_STOREFRONT", raising=False)
    monkeypatch.delenv("INNEROS_COMMERCE_LAB_DEMO", raising=False)
    svc = CommerceService(store=CommerceStore(tmp_path / "receipt.db"),
                          catalog=CatalogService(), broker=MapCredentialBroker({}),
                          use_owner_vault=False)
    set_service(svc)
    order = svc.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC, tenant_id="storefront",
        lines=[{"sku":"SKU-SB-SETUP-1", "quantity":1}],
        buyer_email="private-manager@example.com", terms_version="test",
        client_ip="127.0.0.1", user_agent="Mozilla", order_intent="order",
        notify_buyer=False,
    )["order"]
    now = _now()
    sid = "cs_test_ReceiptTest01234567890123456789"
    with svc.store.transaction() as conn:
        svc.store.create_payment(conn, {
            "payment_id":"pay_receipt_test", "order_id":order["order_id"],
            "provider":"stripe", "environment":"test", "status":"pending",
            "expected_amount":"149.00", "expected_currency":"USD",
            "idempotency_key":"receipt-test", "created_at":now,"updated_at":now,
        })
        svc.store.update_payment_status(conn, "pay_receipt_test", PaymentStatus.PENDING, provider_ref=sid)
    app = FastAPI(); app.include_router(router)
    return TestClient(app), svc, order["order_id"], sid


def test_receipt_recovers_without_browser_storage(receipt_client):
    client, svc, oid, sid = receipt_client
    with svc.store.transaction() as conn:
        svc.store.update_payment_status(conn, "pay_receipt_test", PaymentStatus.SUCCEEDED)
        svc.store.update_order_status(conn, oid, OrderStatus.FULFILLED)
    r = client.post("/api/commerce/stripe/receipt", json={"session_id":sid})
    assert r.status_code == 200
    d = r.json()
    assert d["total"] == "149.00" and d["payment_status"] == "paid"
    assert d["order_id"] == oid and d["sandbox"] is True
    assert d["implementation_status"] == "to_coordinate"
    assert d["lines"][0]["sku"] == "SKU-SB-SETUP-1"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "private-manager" not in r.text
    for k in ("buyer_email","tenant_id","token","direct_cost","commission","margin"):
        assert f'"{k}"' not in r.text


def test_return_never_marks_payment_paid(receipt_client):
    client, svc, oid, sid = receipt_client
    d = client.post("/api/commerce/stripe/receipt", json={"session_id":sid}).json()
    assert d["payment_status"] == "pending"
    assert svc.store.get_order(oid)["status"] == "pending_payment"


def test_invalid_unknown_and_extra_fields_rejected(receipt_client):
    client, _, _, sid = receipt_client
    assert client.post("/api/commerce/stripe/receipt", json={"session_id":"bad"}).status_code == 422
    assert client.post("/api/commerce/stripe/receipt", json={"session_id":sid,"paid":True}).status_code == 422
    assert client.post("/api/commerce/stripe/receipt", json={"session_id":"cs_test_UnknownReceipt0123456789"}).status_code == 404


def test_success_url_includes_real_stripe_placeholder_not_client_status():
    url = checkout_return_url("https://www.innerchispa.us/commerce/confirmation.html?lang=es&session_id=old#old")
    assert "session_id={CHECKOUT_SESSION_ID}" in url
    assert "lang=es" in url
    assert "#old" not in url and "session_id=old" not in url
