from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_commerce.api import router, set_service
from inneros_commerce.catalog import CatalogService
from inneros_commerce.commercial_permissions import permissions_for_item
from inneros_commerce.credentials import MapCredentialBroker
from inneros_commerce.second_brain import (
    internal_calculator,
    internal_policy,
    public_policy,
    public_quote,
)
from inneros_commerce.service import CommerceService
from inneros_commerce.store import CommerceStore


ADMIN = "sb-admin-" + "x" * 40


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("INNEROS_COMMERCE_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("INNEROS_COMMERCE_ORDER_SECRET", "order-test-" + "y" * 40)
    monkeypatch.setenv("INNEROS_COMMERCE_ADMIN_ORIGIN", "https://commerce.test")
    monkeypatch.delenv("INNEROS_COMMERCE_SECOND_BRAIN_TAX_RATE", raising=False)
    svc = CommerceService(
        store=CommerceStore(tmp_path / "second-brain.db"),
        catalog=CatalogService(),
        broker=MapCredentialBroker({}),
        use_owner_vault=False,
    )
    set_service(svc)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app, base_url="https://commerce.test"), svc


def test_public_policy_contains_approved_prices_and_no_internal_costs():
    policy = public_policy()
    prices = {tier["id"]: tier["setup_price"] for tier in policy["tiers"]}
    assert prices == {
        "personal": "171.35",
        "connected_2_3": "286.35",
        "connected_4_5": "435.85",
        "intelligence_6_10": "803.85",
        "enterprise_11_15": "1138.50",
        "enterprise_16_plus": None,
    }
    assert policy["tax"]["included"] is True
    assert policy["tax"]["rate"] == "0.15"
    assert policy["tax"]["configured"] is True
    serialized = json.dumps(policy)
    for private_key in ("direct_cost", "commission_rate", "target_margin", "labor_rate", "min_price_30"):
        assert f'"{private_key}"' not in serialized
    assert '"hours":' not in serialized


def test_public_quote_tiers_and_onsite_extras():
    assert public_quote(users=1)["total"] == "171.35"
    assert public_quote(users=3)["total"] == "286.35"
    assert public_quote(users=5)["total"] == "435.85"
    assert public_quote(users=10)["total"] == "803.85"
    enterprise = public_quote(users=11)
    assert enterprise["total_mode"] == "from"
    assert enterprise["total_from"] == "1138.50"
    assert enterprise["requires_confirmation"] is True
    custom = public_quote(users=16)
    assert custom["total_mode"] == "quote"
    assert custom["total"] is None

    onsite = public_quote(users=1, delivery_mode="onsite", onsite_shift="half_day", city="Guayaquil")
    assert onsite["subtotal_from"] == "229.00"
    assert onsite["total_from"] == "263.35"
    assert onsite["requires_confirmation"] is True

    extra = public_quote(users=1, extras=[{"id": "extra_user", "quantity": 1}])
    assert extra["subtotal_from"] == "214.00"
    assert extra["subtotal_to"] == "244.00"
    assert extra["total_from"] == "246.10"
    assert extra["total_to"] == "280.60"
    assert extra["total_mode"] == "from"
    assert "direct_cost" not in json.dumps(extra)


def test_public_quote_tax_is_included_and_configurable(monkeypatch):
    monkeypatch.setenv("INNEROS_COMMERCE_SECOND_BRAIN_TAX_RATE", "0.15")
    quote = public_quote(users=1)
    assert quote["subtotal"] == "149.00"
    assert quote["tax"] == "22.35"
    assert quote["total"] == "171.35"
    assert quote["tax_configured"] is True
    assert quote["tax_included"] is True
    assert quote["tax_rate_percent"] == "15.00"


def test_internal_calculator_defaults_and_margin():
    calc = internal_calculator(users=1)
    assert calc["costs"]["direct_cost"] == "90.00"
    assert calc["profitability"]["contribution"] == "81.35"
    assert calc["profitability"]["margin_pct"] == "47.48"
    assert calc["profitability"]["status"] == "ok"

    calc3 = internal_calculator(users=3)
    assert calc3["costs"]["direct_cost"] == "159.00"
    assert calc3["profitability"]["contribution"] == "127.35"
    assert calc3["profitability"]["margin_pct"] == "44.47"

    stressed = internal_calculator(
        users=1,
        price="149.00",
        hours="7",
        labor_rate_per_hour="16",
        extras_cost="10",
        commission_rate="0.10",
        payment_fee_rate="0.03",
        payment_fee_fixed="0.30",
        target_margin="0.30",
    )
    assert stressed["costs"]["direct_cost"] == "122.00"
    assert stressed["revenue"]["commission"] == "14.90"
    assert stressed["revenue"]["payment_fee"] == "4.77"
    assert stressed["profitability"]["contribution"] == "7.33"
    assert stressed["profitability"]["status"] == "below_target"
    assert "margin_below_target" in stressed["profitability"]["warnings"]


def test_second_brain_api_public_and_admin_boundaries(client):
    http, svc = client
    policy = http.get("/api/commerce/second-brain/policy")
    assert policy.status_code == 200
    assert "direct_cost" not in policy.text
    quote = http.post("/api/commerce/second-brain/quote", json={"users": 4, "delivery_mode": "remote"})
    assert quote.status_code == 200
    assert quote.json()["total"] == "435.85"
    assert "direct_cost" not in quote.text

    assert http.post("/api/commerce/admin/second-brain/calculator", json={"users": 1}).status_code == 401
    calc = http.post(
        "/api/commerce/admin/second-brain/calculator",
        json={"users": 1},
        headers={"X-InnerOS-Commerce-Admin": ADMIN},
    )
    assert calc.status_code == 200
    assert calc.json()["profitability"]["margin_pct"] == "47.48"
    admin_policy = http.get(
        "/api/commerce/admin/second-brain/policy",
        headers={"X-InnerOS-Commerce-Admin": ADMIN},
    )
    assert admin_policy.status_code == 200
    assert "internal" in admin_policy.json()

    snapshot = http.post(
        "/api/commerce/admin/second-brain/calculator/snapshots",
        json={"inputs": {"users": 1}, "reason": "Escenario base de lanzamiento"},
        headers={"X-InnerOS-Commerce-Admin": ADMIN},
    )
    assert snapshot.status_code == 200
    history = http.get(
        "/api/commerce/admin/second-brain/calculator/history",
        headers={"X-InnerOS-Commerce-Admin": ADMIN},
    )
    assert history.status_code == 200
    assert history.json()["items"][0]["reason"] == "Escenario base de lanzamiento"


def test_launch_skus_reuse_commerce_quote_engine(client):
    http, svc = client
    item = svc.catalog.get("SKU-SB-SETUP-1")
    assert item is not None
    assert item.unit_price == Decimal("171.35")
    perms = permissions_for_item(item)
    assert perms["can_publish"] and perms["can_request_quote"] and perms["can_place_order"]
    assert not perms["can_checkout_test"] and not perms["can_checkout_live"]
    quote_only = permissions_for_item(svc.catalog.get("SKU-SB-SETUP-11-15"))
    assert quote_only["can_request_quote"] and not quote_only["can_place_order"]
    custom = permissions_for_item(svc.catalog.get("SKU-SB-SETUP-CUSTOM"))
    assert custom["can_request_quote"] and not custom["can_place_order"]

    response = http.post(
        "/api/commerce/quotes",
        json={
            "seller_entity": "ent_innerchispa",
            "tenant_id": "storefront",
            "lines": [{"sku": "SKU-SB-SETUP-1", "quantity": 1}],
            "buyer_email": "sb-test@example.com",
            "notes": "Configuración de prueba: 1 usuario remoto",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["quote"]["lines"][0]["unit_price"] == "171.35"


def test_admin_panel_cookie_session_can_use_calculator(client):
    http, _ = client
    login = http.post(
        "/api/commerce/admin/session",
        headers={"Origin": "https://commerce.test", "X-InnerOS-Commerce-Admin": ADMIN},
    )
    assert login.status_code == 200
    csrf = login.json()["csrf"]
    calc = http.post("/api/commerce/admin/second-brain/calculator", json={"users": 1})
    assert calc.status_code == 200
    snapshot = http.post(
        "/api/commerce/admin/second-brain/calculator/snapshots",
        json={"inputs": {"users": 1}, "reason": "Escenario desde panel interno"},
        headers={"Origin": "https://commerce.test", "X-Commerce-CSRF": csrf},
    )
    assert snapshot.status_code == 200
