"""Infrastructure security, single-writer guard, rate limiting, and restart persistence tests."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_commerce.production_app import create_app


def _clear_commerce_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(
        (
            "INNEROS_COMMERCE_DB_PATH",
            "INNEROS_COMMERCE_PLANE",
            "INNEROS_COMMERCE_ROLE",
            "INNEROS_COMMERCE_WRITE_ENABLED",
            "INNEROS_COMMERCE_ADMIN_TOKEN",
            "INNEROS_COMMERCE_CORS_ORIGINS",
            "INNEROS_COMMERCE_RATE_LIMIT_RPM",
            "INNEROS_COMMERCE_STRICT_RATE_LIMIT_RPM",
        )
    ):
        monkeypatch.delenv(key, raising=False)


def test_admin_endpoints_fail_closed_in_cloud_without_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_commerce_env(monkeypatch)
    monkeypatch.setenv("INNEROS_COMMERCE_DB_PATH", str(tmp_path / "commerce.db"))
    monkeypatch.setenv("INNEROS_COMMERCE_PLANE", "cloud")

    client = TestClient(create_app())
    r1 = client.get("/api/commerce/admin/payment-deliveries/pending")
    assert r1.status_code == 401
    assert r1.json()["detail"] == "ops_auth_required"

    r2 = client.post("/api/commerce/admin/emergency-stop?enabled=true")
    assert r2.status_code == 503
    assert r2.json()["detail"] == "admin_token_not_configured"


def test_admin_endpoints_enforce_token_and_allow_valid_bearer_or_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_commerce_env(monkeypatch)
    monkeypatch.setenv("INNEROS_COMMERCE_DB_PATH", str(tmp_path / "commerce.db"))
    monkeypatch.setenv("INNEROS_COMMERCE_PLANE", "cloud")
    monkeypatch.setenv("INNEROS_COMMERCE_ADMIN_TOKEN", "test-admin-secret-xyz")

    client = TestClient(create_app())
    assert client.get("/api/commerce/admin/payment-deliveries/pending").status_code == 401
    assert (
        client.get(
            "/api/commerce/admin/payment-deliveries/pending",
            headers={"X-Commerce-Admin-Token": "wrong"},
        ).status_code
        == 401
    )

    ok_header = client.get(
        "/api/commerce/admin/payment-deliveries/pending",
        headers={"X-Commerce-Admin-Token": "test-admin-secret-xyz"},
    )
    assert ok_header.status_code == 200

    ok_bearer = client.post(
        "/api/commerce/admin/emergency-stop?enabled=false",
        headers={"Authorization": "Bearer test-admin-secret-xyz"},
    )
    assert ok_bearer.status_code == 200


def test_backup_readonly_blocks_concurrent_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_commerce_env(monkeypatch)
    monkeypatch.setenv("INNEROS_COMMERCE_DB_PATH", str(tmp_path / "commerce.db"))
    monkeypatch.setenv("INNEROS_COMMERCE_PLANE", "local")
    monkeypatch.setenv("INNEROS_COMMERCE_ROLE", "backup_readonly")

    client = TestClient(create_app())
    readyz = client.get("/api/commerce/readyz")
    assert readyz.status_code == 200
    assert readyz.json()["write_enabled"] is False
    assert readyz.json()["datafast_enabled"] is False

    plane = client.get("/api/commerce/plane")
    assert plane.status_code == 200
    assert plane.json()["role"] == "backup_readonly"
    assert plane.json()["write_enabled"] is False

    blocked_order = client.post(
        "/api/commerce/orders",
        json={
            "seller_entity": "ent_innerchispa",
            "tenant_id": "t1",
            "lines": [{"sku": "SKU-1", "quantity": 1}],
            "buyer_email": "buyer@example.com",
            "terms_version": "v1",
        },
    )
    assert blocked_order.status_code == 503
    assert blocked_order.json()["error"] == "read_only_backup_node"

    blocked_webhook = client.post(
        "/api/commerce/stripe/webhook/test",
        headers={"Stripe-Signature": "t=1,v1=abc"},
        content=b"{}",
    )
    assert blocked_webhook.status_code == 503


def test_security_headers_cors_and_rate_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_commerce_env(monkeypatch)
    monkeypatch.setenv("INNEROS_COMMERCE_DB_PATH", str(tmp_path / "commerce.db"))
    monkeypatch.setenv("INNEROS_COMMERCE_PLANE", "cloud")
    monkeypatch.setenv("INNEROS_COMMERCE_STRICT_RATE_LIMIT_RPM", "2")
    monkeypatch.setenv("INNEROS_COMMERCE_LAB_DEMO", "true")
    monkeypatch.setenv("INNEROS_COMMERCE_PUBLIC_TENANTS", "t1,innerchispa")

    client = TestClient(create_app())
    plane = client.get("/api/commerce/plane")
    assert plane.status_code == 200
    assert plane.headers["X-Content-Type-Options"] == "nosniff"
    assert plane.headers["X-Frame-Options"] == "DENY"
    assert "Strict-Transport-Security" in plane.headers
    assert "*" not in plane.json()["cors_origins"]
    assert "http://localhost:8765" not in plane.json()["cors_origins"]

    payload = {
        "seller_entity": "ent_innerchispa",
        "tenant_id": "t1",
        "lines": [{"sku": "SKU-WEB-LAUNCH", "quantity": 1}],
        "buyer_email": "buyer@example.com",
        "terms_version": "v1",
    }
    assert client.post("/api/commerce/orders", json=payload).status_code == 200
    assert client.post("/api/commerce/orders", json=payload).status_code == 200
    r3 = client.post("/api/commerce/orders", json=payload)
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1


def test_sqlite_persistence_across_app_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_commerce_env(monkeypatch)
    db_file = tmp_path / "persist.db"
    monkeypatch.setenv("INNEROS_COMMERCE_DB_PATH", str(db_file))
    monkeypatch.setenv("INNEROS_COMMERCE_PLANE", "local")
    monkeypatch.setenv("INNEROS_COMMERCE_ROLE", "dev")
    monkeypatch.setenv("INNEROS_COMMERCE_LAB_DEMO", "true")
    monkeypatch.setenv("INNEROS_COMMERCE_PUBLIC_TENANTS", "persist-tenant,innerchispa")
    monkeypatch.setenv("INNEROS_COMMERCE_ADMIN_TOKEN", "persist-admin")
    monkeypatch.setenv("INNEROS_COMMERCE_ORDER_SECRET", "persist-order-secret")

    app1 = create_app()
    c1 = TestClient(app1)
    cat = c1.get(
        "/api/commerce/catalog/ent_innerchispa?public_only=false",
        headers={"X-Commerce-Admin-Token": "persist-admin"},
    ).json()
    assert cat["items"], "expected at least one SKU in catalog"
    sku = cat["items"][0]["sku"]

    order_resp = c1.post(
        "/api/commerce/orders",
        json={
            "seller_entity": "ent_innerchispa",
            "tenant_id": "persist-tenant",
            "lines": [{"sku": sku, "quantity": 1}],
            "buyer_email": "persist@example.com",
            "terms_version": "gov03-v0.1",
        },
    )
    assert order_resp.status_code == 200, order_resp.text
    order_body = order_resp.json()
    order_id = order_body["order"]["order_id"]
    order_token = order_body["order_access_token"]

    # Simulate process restart with a brand new app instance reading same SQLite DB
    app2 = create_app()
    c2 = TestClient(app2)
    reconcile = c2.get(
        f"/api/commerce/orders/{order_id}?tenant_id=persist-tenant",
        headers={"X-Commerce-Order-Token": order_token},
    )
    assert reconcile.status_code == 200, reconcile.text
    assert reconcile.json()["order_id"] == order_id
