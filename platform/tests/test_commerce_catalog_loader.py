from __future__ import annotations

import os
import sys
from pathlib import Path

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_commerce.catalog import CatalogService, LAB_DEMO_CATALOG
from inneros_commerce.catalog_loader import catalog_path, load_catalog_file
from decimal import Decimal

from inneros_commerce.models import SellerEntity


def test_approved_catalog_loads_238_skus() -> None:
    p = PLATFORM_ROOT / "inneros_commerce" / "data" / "catalog_approved.json"
    if not p.is_file():
        items, meta = load_catalog_file(catalog_path())
        assert len(items) >= 8
        return
    items, meta = load_catalog_file(p)
    assert len(items) == 238
    assert meta.get("catalog_version")
    ess = items.get("SKU-CONNECT-ESS-MONTHLY")
    assert ess is not None
    assert ess.unit_price == Decimal("39.00")
    assert ess.checkout_enabled is False
    assert not ess.allows_checkout()
    assert sum(1 for i in items.values() if i.checkout_enabled) == 0


def test_storefront_browse_lists_non_internal_skus() -> None:
    p = PLATFORM_ROOT / "inneros_commerce" / "data" / "catalog_approved.json"
    if not p.is_file():
        pytest.skip("full catalog not present")
    from inneros_commerce.catalog import CatalogService
    from inneros_commerce.commercial_permissions import storefront_visible
    from inneros_commerce.models import SellerEntity

    svc = CatalogService()
    browse = svc.list_for_seller(SellerEntity.INNERCHISPA_LLC, storefront_browse=True)
    public = svc.list_for_seller(SellerEntity.INNERCHISPA_LLC, public_offer=True)
    assert len(browse) == len(public)
    # Owner must set publicar_web before SKUs appear on storefront.
    eligible = sum(1 for i in svc._items.values() if storefront_visible(i))
    assert eligible == len(browse)


def test_no_silent_demo_fallback_without_lab_flag(monkeypatch) -> None:
    monkeypatch.delenv("INNEROS_COMMERCE_LAB_DEMO", raising=False)
    monkeypatch.delenv("INNEROS_COMMERCE_CATALOG_JSON", raising=False)
    svc = CatalogService()
    assert "SKU-WEB-LAUNCH" not in svc._items  # lab demo alias only
    assert len(svc._items) == 258
    assert svc.get("SKU-SB-SETUP-1") is not None
    assert svc.get("SKU-WEB-EXPRESS") is not None


def test_web_launch_prices_and_permissions() -> None:
    from inneros_commerce.commercial_permissions import permissions_for_item

    svc = CatalogService()
    expected = {
        "SKU-WEB-EXPRESS": Decimal("299.00"),
        "SKU-WEB-PRO": Decimal("599.00"),
        "SKU-WEB-CONVERSION": Decimal("799.00"),
        "SKU-WEB-CATALOG": Decimal("849.00"),
        "SKU-WEB-STORE": Decimal("1199.00"),
        "SKU-WEB-INTELLIGENCE": Decimal("1799.00"),
        "SKU-WEB-COMMERCE-INTELLIGENCE": Decimal("2499.00"),
    }
    for sku, price in expected.items():
        item = svc.get(sku)
        assert item is not None and item.unit_price == price, sku
    fixed = permissions_for_item(svc.get("SKU-WEB-EXPRESS"))
    assert fixed["can_publish"] and fixed["can_request_quote"] and fixed["can_place_order"]
    quote_only = permissions_for_item(svc.get("SKU-WEB-INTELLIGENCE"))
    assert quote_only["can_request_quote"] and not quote_only["can_place_order"]
    assert svc.get("SKU-WEB-OPERATIVE").price_tbd is True
    assert svc.get("SKU-WEB-CARE-MONTHLY").billing_kind == "monthly"


def test_lab_demo_explicit(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_COMMERCE_LAB_DEMO", "true")
    svc = CatalogService()
    assert svc.get("SKU-WEB-LAUNCH") is not None


def test_public_list_excludes_internal_only() -> None:
    svc = CatalogService(LAB_DEMO_CATALOG)
    public = svc.list_for_seller(SellerEntity.INNERCHISPA_LLC, public_offer=True)
    assert len(public) == 2
