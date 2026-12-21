"""Infrastructure security, single-writer guard, trusted-proxy rate limiting, and restart persistence tests."""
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
    for key in (
        "INNEROS_COMMERCE_DB_PATH",
        "INNEROS_COMMERCE_PLANE",
        "INNEROS_COMMERCE_ROLE",
        "INNEROS_COMMERCE_WRITE_ENABLED",
        "INNEROS_COMMERCE_ADMIN_TOKEN",
        "INNEROS_COMMERCE_OPS_TOKEN",
        "INNEROS_COMMERCE_CORS_ORIGINS",
        "INNEROS_COMMERCE_RATE_LIMIT_RPM",
        "INNEROS_COMMERCE_STRICT_RATE_LIMIT_RPM",
        "INNEROS_COMMERCE_TRUST_PROXY",
        "INNEROS_COMMERCE_TRUSTED_PROXIES",
        "INNEROS_COMMERCE_LAB_DEMO",
    ):
        monkeypatch.delenv(key, raising=False)


def test_admin_and_ops_endpoints_fail_closed_and_enforce_cursor_auth(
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

    monkeypatch.setenv("INNEROS_COMMERCE_ADMIN_TOKEN", "admin-secret-xyz")
    monkeypatch.setenv("INNEROS_COMMERCE_OPS_TOKEN", "ops-secret-abc")
    client = TestClient(create_app())
    assert client.get("/api/commerce/admin/payment-deliveries/pending").status_code == 401
    assert client.post("/api/commerce/admin/emergency-stop?enabled=false").status_code == 401

    # Wrong tokens rejected
    assert (
        client.get(
            "/api/commerce/admin/payment-deliveries/pending",
            headers={"X-InnerOS-Commerce-Ops": "wrong"},
        ).status_code
        == 401
    )
    # Ops token allowed on ops routes, rejected on admin-only routes
    assert (
        client.get(
            "/api/commerce/admin/payment-deliveries/pending",
            headers={"X-InnerOS-Commerce-Ops": "ops-secret-abc"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/commerce/admin/emergency-stop?enabled=false",
            headers={"X-InnerOS-Commerce-Ops": "ops-secret-abc"},
        ).status_code
        == 401
    )

    # Admin token via X-InnerOS-Commerce-Admin and Authorization: Bearer
    assert (
        client.post(
            "/api/commerce/admin/emergency-stop?enabled=false",
            headers={"X-InnerOS-Commerce-Admin": "admin-secret-xyz"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/commerce/admin/emergency-stop?enabled=false",
            headers={"Authorization": "Bearer admin-secret-xyz"},
        ).status_code
        == 200
    )


def test_backup_readonly_blocks_all_mutating_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_commerce_env(monkeypatch)
    monkeypatch.setenv("INNEROS_COMMERCE_DB_PATH", str(tmp_path / "commerce.db"))
    monkeypatch.setenv("INNEROS_COMMERCE_PLANE", "local")
    monkeypatch.setenv("INNEROS_COMMERCE_ROLE", "backup_readonly")
    monkeypatch.setenv("INNEROS_COMMERCE_ADMIN_TOKEN", "admin-secret-xyz")

    client = TestClient(create_app())
    readyz = client.get("/api/commerce/readyz")
    assert readyz.status_code == 200
    assert readyz.json()["write_enabled"] is False
    assert readyz.json()["datafast_enabled"] is False

    mutating_calls = [
        ("POST", "/api/commerce/quotes", {"seller_entity": "ent_innerchispa", "tenant_id": "storefront", "lines": [{"sku": "SKU-1", "quantity": 1}], "buyer_email": "b@example.com"}),
        ("POST", "/api/commerce/carts/checkout", {"tenant_id": "storefront", "lines": [{"sku": "SKU-1", "quantity": 1}], "buyer_email": "b@example.com", "terms_version": "v1"}),
        ("POST", "/api/commerce/orders", {"seller_entity": "ent_innerchispa", "tenant_id": "storefront", "lines": [{"sku": "SKU-1", "quantity": 1}], "buyer_email": "b@example.com", "terms_version": "v1"}),
        ("POST", "/api/commerce/stripe/checkout", {"order_id": "o1", "tenant_id": "storefront", "idempotency_key": "k1", "success_url": "https://innerchispa.us/ok", "cancel_url": "https://innerchispa.us/cancel"}),
        ("POST", "/api/commerce/stripe/payment-link", {"order_id": "o1", "tenant_id": "storefront", "idempotency_key": "k2"}),
        ("POST", "/api/commerce/stripe/webhook/test", {}),
        ("POST", "/api/commerce/admin/email-outbox/process", {}),
        ("POST", "/api/commerce/admin/orders/o1/confirm-payment", {}),
        ("POST", "/api/commerce/admin/orders/o1/activate", {}),
        ("POST", "/api/commerce/admin/emergency-stop?enabled=true", {}),
    ]
    for method, path, body in mutating_calls:
        resp = client.request(
            method,
            path,
            json=body,
            headers={"X-InnerOS-Commerce-Admin": "admin-secret-xyz"},
        )
        assert resp.status_code == 503, f"{path} returned {resp.status_code}"
        assert resp.json()["error"] == "read_only_backup_node"


def test_security_headers_cors_and_untrusted_xff_cannot_bypass_ratelimit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_commerce_env(monkeypatch)
    monkeypatch.setenv("INNEROS_COMMERCE_DB_PATH", str(tmp_path / "commerce.db"))
    monkeypatch.setenv("INNEROS_COMMERCE_PLANE", "cloud")
    monkeypatch.setenv("INNEROS_COMMERCE_STRICT_RATE_LIMIT_RPM", "2")
    monkeypatch.setenv("INNEROS_COMMERCE_LAB_DEMO", "true")
    monkeypatch.setenv("INNEROS_COMMERCE_PUBLIC_TENANTS", "storefront,innerchispa")
    # Default trusted proxies is 127.0.0.1/32,::1/128; TestClient peer "testclient" is NOT trusted.

    client = TestClient(create_app())
    plane = client.get("/api/commerce/plane")
    assert plane.status_code == 200
    assert plane.headers["X-Content-Type-Options"] == "nosniff"
    assert plane.headers["X-Frame-Options"] == "DENY"
    assert "Strict-Transport-Security" in plane.headers
    assert "*" not in plane.json()["cors_origins"]
    assert "http://localhost:8765" not in plane.json()["cors_origins"]

    # CORS preflight includes Cursor auth headers
    preflight = client.options(
        "/api/commerce/orders",
        headers={
            "Origin": "https://innerchispa.us",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-InnerOS-Commerce-Admin,X-Commerce-Order-Token",
        },
    )
    assert preflight.status_code == 200
    allow_headers = preflight.headers.get("access-control-allow-headers", "").lower()
    assert "x-inneros-commerce-admin" in allow_headers
    assert "x-commerce-order-token" in allow_headers

    payload = {
        "seller_entity": "ent_innerchispa",
        "tenant_id": "storefront",
        "lines": [{"sku": "SKU-WEB-LAUNCH", "quantity": 1}],
        "buyer_email": "buyer@example.com",
        "terms_version": "v1",
    }
    # Spoofing different X-Forwarded-For values from untrusted peer MUST NOT bypass rate limit
    assert client.post("/api/commerce/orders", json=payload, headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    assert client.post("/api/commerce/orders", json=payload, headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 200
    r3 = client.post("/api/commerce/orders", json=payload, headers={"X-Forwarded-For": "3.3.3.3"})
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1


def test_sqlite_persistence_across_app_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_commerce_env(monkeypatch)
    db_file = tmp_path / "persist.db"
    monkeypatch.setenv("INNEROS_COMMERCE_DB_PATH", str(db_file))
    monkeypatch.setenv("INNEROS_COMMERCE_PLANE", "staging")
    monkeypatch.setenv("INNEROS_COMMERCE_ROLE", "staging")
    monkeypatch.setenv("INNEROS_COMMERCE_ADMIN_TOKEN", "admin-secret-xyz")
    monkeypatch.setenv("INNEROS_COMMERCE_LAB_DEMO", "true")
    monkeypatch.setenv("INNEROS_COMMERCE_PUBLIC_TENANTS", "storefront,persist-tenant,innerchispa")
    monkeypatch.setenv("INNEROS_COMMERCE_ADMIN_TOKEN", "persist-admin")
    monkeypatch.setenv("INNEROS_COMMERCE_ORDER_SECRET", "persist-order-secret")

    app1 = create_app()
    c1 = TestClient(app1)
    cat = c1.get(
        "/api/commerce/catalog/ent_innerchispa?public_only=false",
        headers={"X-InnerOS-Commerce-Admin": "persist-admin"},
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


def test_smtp2go_per_entity_senders(monkeypatch: pytest.MonkeyPatch) -> None:
    from inneros_commerce.smtp2go_client import sender_for_entity

    assert sender_for_entity("ent_innerchispa") == "commerce@innerchispa.us"
    assert sender_for_entity("ent_pcdoctor") == "commerce@pcdoctor.com.ec"
    assert sender_for_entity("pcdoctor_ai") == "commerce@pcdoctor.ai"
    assert sender_for_entity("creatorcore") == "commerce@creatorcore.ai"
    monkeypatch.setenv("SMTP2GO_SENDER_INNERCHISPA", "ventas@innerchispa.us")
    assert sender_for_entity("ent_innerchispa") == "ventas@innerchispa.us"
