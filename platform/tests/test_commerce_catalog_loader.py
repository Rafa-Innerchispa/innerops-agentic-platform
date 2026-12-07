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


def test_seed_catalog_loads_p0_ladder() -> None:
    items, meta = load_catalog_file(catalog_path())
    assert len(items) >= 8
    assert meta.get("catalog_version")
    ess = items.get("SKU-CONNECT-ESS-MONTH")
    assert ess is not None
    assert ess.unit_price == Decimal("39.00")
    assert ess.checkout_enabled is False
    assert not ess.allows_checkout()


def test_no_silent_demo_fallback_without_lab_flag(monkeypatch) -> None:
    monkeypatch.delenv("INNEROS_COMMERCE_LAB_DEMO", raising=False)
    monkeypatch.setenv("INNEROS_COMMERCE_CATALOG_JSON", str(catalog_path()))
    svc = CatalogService()
    assert "SKU-WEB-LAUNCH" not in svc._items
    assert "SKU-CONNECT-ESS-MONTH" in svc._items


def test_lab_demo_explicit(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_COMMERCE_LAB_DEMO", "true")
    svc = CatalogService()
    assert svc.get("SKU-WEB-LAUNCH") is not None


def test_public_list_excludes_internal_only() -> None:
    svc = CatalogService(LAB_DEMO_CATALOG)
    public = svc.list_for_seller(SellerEntity.INNERCHISPA_LLC, public_offer=True)
    assert public == []