from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_commerce.api import set_service
from inneros_commerce.catalog import CatalogService, LAB_DEMO_CATALOG
from inneros_commerce.models import CommercialStatus, SellerEntity
from inneros_commerce.models import CatalogItem
from decimal import Decimal
from inneros_commerce.payment_guardian import GuardianConfig, PaymentGuardian
from inneros_commerce.service import CommerceService
from inneros_commerce.staging_app import app
from inneros_commerce.store import CommerceStore


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("INNEROS_COMMERCE_PUBLIC_TENANTS", "innerchispa")
    items = dict(LAB_DEMO_CATALOG)
    items["SKU-QUOTE-ONLY"] = CatalogItem(
        sku="SKU-QUOTE-ONLY",
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        title="Quote only SKU",
        unit_price=Decimal("0"),
        currency="USD",
        inventory=None,
        commercial_status=CommercialStatus.QUOTE_ONLY,
        price_tbd=True,
        metadata={"publicar_web": True, "solo_cotizacion": True},
    )
    svc = CommerceService(
        store=CommerceStore(),
        catalog=CatalogService(items),
        guardian=PaymentGuardian(CommerceStore(), GuardianConfig(max_checkout_attempts_per_email_hour=50)),
        use_owner_vault=False,
    )
    set_service(svc)
    return TestClient(app)


def test_quote_submission(client: TestClient) -> None:
    r = client.post(
        "/api/commerce/quotes",
        json={
            "seller_entity": "ent_innerchispa",
            "tenant_id": "innerchispa",
            "lines": [{"sku": "SKU-QUOTE-ONLY", "quantity": 1}],
            "buyer_email": "quote@example.com",
            "notes": "Access One pilot",
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["reference_code"].startswith("ICQ-")


def test_mixed_cart_splits_sellers(client: TestClient) -> None:
    r = client.post(
        "/api/commerce/carts/checkout",
        json={
            "tenant_id": "innerchispa",
            "lines": [
                {"sku": "SKU-WEB-LAUNCH", "quantity": 1},
                {"sku": "SKU-PCD-SUPPORT", "quantity": 1},
            ],
            "buyer_email": "mix@example.com",
            "terms_version": "gov03-v0.1",
            "order_intent": "checkout",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["seller_count"] == 2
    assert len(body["orders"]) == 2