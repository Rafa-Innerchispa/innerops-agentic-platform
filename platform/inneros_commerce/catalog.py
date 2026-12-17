from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

from inneros_commerce.catalog_loader import load_catalog_file
from inneros_commerce.commercial_permissions import buyer_catalog_payload, storefront_visible
from inneros_commerce.models import CatalogItem, CommercialStatus, SellerEntity

# Lab-only demo SKUs — never used in production unless INNEROS_COMMERCE_LAB_DEMO=true
LAB_DEMO_CATALOG: dict[str, CatalogItem] = {
    "SKU-WEB-LAUNCH": CatalogItem(
        sku="SKU-WEB-LAUNCH",
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        title="Web Factory Launch (demo)",
        unit_price=Decimal("590.00"),
        currency="USD",
        inventory=None,
        commercial_status=CommercialStatus.APPROVED,
        checkout_enabled=True,
        metadata={"publicar_web": True, "checkout_test_enabled": True, "pedido_autorizado": True},
    ),
    "SKU-CONNECT-BIZ": CatalogItem(
        sku="SKU-CONNECT-BIZ",
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        title="InnerOS Connect Business (demo)",
        unit_price=Decimal("49.00"),
        currency="USD",
        inventory=None,
        subscription_interval="month",
        commercial_status=CommercialStatus.APPROVED,
        checkout_enabled=True,
        metadata={"publicar_web": True, "checkout_test_enabled": True, "pedido_autorizado": True},
    ),
    "SKU-PCD-SUPPORT": CatalogItem(
        sku="SKU-PCD-SUPPORT",
        seller_entity=SellerEntity.PCDOCTOR_SA,
        title="Soporte PC Doctor (demo)",
        unit_price=Decimal("120.00"),
        currency="USD",
        inventory=100,
        commercial_status=CommercialStatus.APPROVED,
        checkout_enabled=True,
        metadata={"publicar_web": True, "checkout_test_enabled": True, "pedido_autorizado": True},
    ),
}

# Back-compat alias for tests that import DEFAULT_CATALOG
DEFAULT_CATALOG = LAB_DEMO_CATALOG

_SECOND_BRAIN_LAUNCH_PATH = Path(__file__).resolve().parent / "data" / "second_brain_launch_catalog.json"
_WEB_LAUNCH_PATH = Path(__file__).resolve().parent / "data" / "web_launch_catalog.json"


def _merge_launch_catalog(items: dict[str, CatalogItem], meta: dict) -> tuple[dict[str, CatalogItem], dict]:
    """Attach approved launch SKUs without rewriting the historical 238-row catalog."""
    if _SECOND_BRAIN_LAUNCH_PATH.is_file():
        extra, _ = load_catalog_file(_SECOND_BRAIN_LAUNCH_PATH)
        items.update(extra)
        meta = dict(meta)
        meta["launch_policy_version"] = "second-brain-launch-2026-12-16-v2"
    if _WEB_LAUNCH_PATH.is_file():
        extra, _ = load_catalog_file(_WEB_LAUNCH_PATH)
        items.update(extra)
        meta = dict(meta)
        meta["web_launch_policy_version"] = "web-launch-2026-12-17-v1"
    return items, meta


def _load_production_items() -> tuple[dict[str, CatalogItem], dict]:
    if os.environ.get("INNEROS_COMMERCE_LAB_DEMO", "").lower() in ("1", "true", "yes"):
        return dict(LAB_DEMO_CATALOG), {"catalog_version": "lab-demo"}
    try:
        items, meta = load_catalog_file()
        return _merge_launch_catalog(items, meta)
    except (FileNotFoundError, OSError, ValueError):
        return {}, {}


class CatalogService:
    def __init__(self, items: dict[str, CatalogItem] | None = None) -> None:
        if items is not None:
            self._items = dict(items)
            self._meta = {}
        else:
            self._items, self._meta = _load_production_items()

    @property
    def meta(self) -> dict:
        return dict(self._meta)

    def reload_from_file(self) -> int:
        loaded, meta = load_catalog_file()
        loaded, meta = _merge_launch_catalog(loaded, meta)
        self._items = loaded
        self._meta = meta
        return len(self._items)

    def tracked_skus(self) -> list[tuple[str, int]]:
        return [(sku, item.inventory) for sku, item in self._items.items() if item.inventory is not None]

    def get_for_tenant(self, sku: str, tenant_id: str) -> CatalogItem | None:
        item = self.get(sku)
        if tenant_id == "storefront" and getattr(self, "offer_store", None) is not None:
            from inneros_commerce.catalog_admin import apply_offer
            if os.environ.get("INNEROS_COMMERCE_MANAGED_STOREFRONT") == "true":
                from inneros_commerce.catalog_admin import saved_offer
                if saved_offer(self.offer_store, sku)[1] is None:
                    return None
            return apply_offer(self.offer_store, item)
        return item

    def get(self, sku: str) -> CatalogItem | None:
        return self._items.get(sku)

    def list_for_seller(
        self,
        seller: SellerEntity,
        *,
        public_offer: bool = False,
        storefront_browse: bool = False,
    ) -> list[CatalogItem]:
        out = [i for i in self._items.values() if i.seller_entity == seller]
        if (storefront_browse or public_offer) and getattr(self, "offer_store", None) is not None:
            from inneros_commerce.catalog_admin import apply_offer
            if os.environ.get("INNEROS_COMMERCE_MANAGED_STOREFRONT") == "true":
                from inneros_commerce.catalog_admin import saved_offer
                out = [i for i in out if saved_offer(self.offer_store, i.sku)[1] is not None]
            out = [apply_offer(self.offer_store, i) for i in out]
        if storefront_browse or public_offer:
            out = [i for i in out if storefront_visible(i)]
        return sorted(out, key=lambda x: x.sku)

    def list_families(self, seller: SellerEntity, *, storefront: bool = True) -> list[dict[str, str | int]]:
        groups: dict[str, int] = {}
        for item in self.list_for_seller(seller, storefront_browse=storefront, public_offer=not storefront):
            fam = item.family or item.metadata.get("linea_negocio") or item.metadata.get("familia_comercial") or "general"
            groups[str(fam)] = groups.get(str(fam), 0) + 1
        return [{"family": k, "sku_count": v} for k, v in sorted(groups.items())]

    def assert_seller_match(self, sku: str, seller: SellerEntity, tenant_id: str = "") -> CatalogItem:
        item = self.get_for_tenant(sku, tenant_id)
        if not item:
            raise KeyError("unknown_sku")
        if item.seller_entity != seller:
            raise PermissionError("seller_entity_mismatch")
        return item

    def assert_checkout_allowed(self, sku: str, seller: SellerEntity) -> CatalogItem:
        item = self.assert_seller_match(sku, seller)
        if not item.allows_checkout():
            raise PermissionError("checkout_not_enabled")
        return item
