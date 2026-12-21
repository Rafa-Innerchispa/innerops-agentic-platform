from __future__ import annotations

import sys
from pathlib import Path

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_commerce.catalog import CatalogService, LAB_DEMO_CATALOG
from inneros_commerce.models import SellerEntity
from inneros_commerce.service import CommerceService
from inneros_commerce.store import CommerceStore


def test_fulfillment_records_sqlite_entitlement() -> None:
    store = CommerceStore(":memory:")
    svc = CommerceService(
        store=store,
        catalog=CatalogService(LAB_DEMO_CATALOG),
        use_owner_vault=False,
    )
    order = svc.create_order(
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        tenant_id="innerchispa",
        lines=[{"sku": "SKU-WEB-LAUNCH", "quantity": 1}],
        buyer_email="buyer@demo.local",
        terms_version="2026-12-04",
        client_ip="127.0.0.1",
    )
    assert order["ok"]
    oid = order["order"]["order_id"]
    pay_id = store.new_payment_id()
    with store.transaction() as conn:
        store.create_payment(
            conn,
            {
                "payment_id": pay_id,
                "order_id": oid,
                "provider": "stripe",
                "environment": "test",
                "status": "created",
                "expected_amount": str(order["order"]["total"]),
                "expected_currency": "USD",
                "idempotency_key": "idem-ent-1",
                "created_at": "2026-12-04T00:00:00+00:00",
                "updated_at": "2026-12-04T00:00:00+00:00",
            },
        )
    result = svc._finalize_paid_order(oid, pay_id, "cs_test_ent", actor="test")
    assert result["ok"] and result["fulfilled"]
    ents = svc.list_tenant_entitlements("innerchispa")
    assert len(ents) == 1
    assert ents[0]["module_ids"] == ["access_one"]


def test_inventory_reserve_decrements() -> None:
    store = CommerceStore(":memory:")
    store.seed_catalog_inventory("SKU-PCD-SUPPORT", 3)
    with store.transaction() as conn:
        assert store.reserve_inventory(conn, "SKU-PCD-SUPPORT", 2)
        assert store.reserve_inventory(conn, "SKU-PCD-SUPPORT", 1)
        assert not store.reserve_inventory(conn, "SKU-PCD-SUPPORT", 1)