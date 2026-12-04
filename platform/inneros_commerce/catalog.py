from __future__ import annotations

from decimal import Decimal

from inneros_commerce.models import CatalogItem, SellerEntity

# SYNTHETIC demo catalog — prices authoritative on server only.
DEFAULT_CATALOG: dict[str, CatalogItem] = {
    "SKU-WEB-LAUNCH": CatalogItem(
        sku="SKU-WEB-LAUNCH",
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        title="Web Factory Launch (demo)",
        unit_price=Decimal("590.00"),
        currency="USD",
        inventory=None,
    ),
    "SKU-CONNECT-BIZ": CatalogItem(
        sku="SKU-CONNECT-BIZ",
        seller_entity=SellerEntity.INNERCHISPA_LLC,
        title="InnerOS Connect Business (demo)",
        unit_price=Decimal("49.00"),
        currency="USD",
        inventory=None,
        subscription_interval="month",
    ),
    "SKU-PCD-SUPPORT": CatalogItem(
        sku="SKU-PCD-SUPPORT",
        seller_entity=SellerEntity.PCDOCTOR_SA,
        title="Soporte PC Doctor (demo)",
        unit_price=Decimal("120.00"),
        currency="USD",
        inventory=100,
    ),
}


class CatalogService:
    def __init__(self, items: dict[str, CatalogItem] | None = None) -> None:
        self._items = dict(items or DEFAULT_CATALOG)

    def tracked_skus(self) -> list[tuple[str, int]]:
        return [(sku, item.inventory) for sku, item in self._items.items() if item.inventory is not None]

    def get(self, sku: str) -> CatalogItem | None:
        return self._items.get(sku)

    def list_for_seller(self, seller: SellerEntity) -> list[CatalogItem]:
        return [i for i in self._items.values() if i.seller_entity == seller]

    def assert_seller_match(self, sku: str, seller: SellerEntity) -> CatalogItem:
        item = self._items.get(sku)
        if not item:
            raise KeyError("unknown_sku")
        if item.seller_entity != seller:
            raise PermissionError("seller_entity_mismatch")
        return item