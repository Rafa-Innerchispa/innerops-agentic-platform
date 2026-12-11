"""Derive buyer-visible commercial permissions from catalog rows (no internal costs)."""

from __future__ import annotations

from typing import Any

from inneros_commerce.models import CatalogItem, CommercialStatus


def _meta_bool(item: CatalogItem, key: str) -> bool:
    return bool(item.metadata.get(key))


def _is_no_publicar(item: CatalogItem) -> bool:
    if item.metadata.get("no_publicar"):
        return True
    estado = str(item.metadata.get("estado") or "").lower().replace(" ", "_")
    return estado == "no_publicar"


def permissions_for_item(item: CatalogItem) -> dict[str, bool]:
    """Visibility, quote, order, and checkout are independently authorized."""
    explicit = item.metadata.get("storefront_permissions")
    if isinstance(explicit, dict):
        # Only server-validated storefront revisions set this field.
        return {key: explicit.get(key) is True for key in (
            "can_publish", "can_request_quote", "can_place_order", "can_checkout_test", "can_checkout_live")}
    status = item.commercial_status
    internal = status is CommercialStatus.INTERNAL
    quote_only = status is CommercialStatus.QUOTE_ONLY or _meta_bool(item, "solo_cotizacion")
    has_price = not item.price_tbd and item.unit_price > 0
    blocked = internal or _is_no_publicar(item) or item.metadata.get("requiere_aprobacion_owner")

    can_publish = not blocked and item.metadata.get("publicar_web") is True

    can_request_quote = can_publish and (
        quote_only or status in (CommercialStatus.PROPOSAL, CommercialStatus.PILOT, CommercialStatus.APPROVED)
    )

    order_authorized = status is CommercialStatus.APPROVED and (
        _meta_bool(item, "pedido_autorizado")
        or _meta_bool(item, "checkout_test_enabled")
        or _meta_bool(item, "checkout_live_enabled")
        or (item.checkout_enabled and not item.metadata.get("requiere_aprobacion_owner"))
    )
    can_place_order = can_publish and has_price and order_authorized and not quote_only

    checkout_test = (
        can_place_order
        and _meta_bool(item, "checkout_test_enabled")
        and not _meta_bool(item, "checkout_live_only")
    )
    checkout_live = can_place_order and _meta_bool(item, "checkout_live_enabled")

    if item.metadata.get("stripe_ok") is False:
        checkout_test = False
        checkout_live = False

    return {
        "can_publish": can_publish,
        "can_request_quote": can_request_quote,
        "can_place_order": can_place_order,
        "can_checkout_test": checkout_test,
        "can_checkout_live": checkout_live,
    }


def buyer_catalog_payload(item: CatalogItem) -> dict[str, Any]:
    perms = permissions_for_item(item)
    payload: dict[str, Any] = {
        "sku": item.sku,
        "title": item.title,
        "unit_price": str(item.unit_price) if not item.price_tbd else None,
        "price_tbd": item.price_tbd,
        "currency": item.currency,
        "subscription_interval": item.subscription_interval,
        "billing_kind": item.billing_kind,
        "commercial_status": item.commercial_status.value,
        "family": item.family,
        "related_sku": item.related_sku,
        "permissions": perms,
    }
    if item.inventory is not None and perms["can_place_order"]:
        payload["inventory"] = item.inventory
    meta = item.metadata
    for key in ("pagina_web", "prioridad", "qué_incluye", "qué_NO_incluye", "proveedor_objetivo", "storefront_channels", "storefront_revision"):
        if key in meta:
            payload[key] = meta[key]
    return payload


def storefront_visible(item: CatalogItem) -> bool:
    if _is_no_publicar(item) or item.commercial_status is CommercialStatus.INTERNAL:
        return False
    perms = permissions_for_item(item)
    return perms["can_publish"] and (
        perms["can_request_quote"] or perms["can_place_order"] or item.price_tbd
    )


def assert_checkout_environment(item: CatalogItem, environment: str) -> None:
    perms = permissions_for_item(item)
    if environment == "live":
        if not perms["can_checkout_live"]:
            raise PermissionError("checkout_live_not_enabled")
    elif environment == "test":
        if not perms["can_checkout_test"]:
            raise PermissionError("checkout_test_not_enabled")
    else:
        raise ValueError("invalid_environment")


def assert_order_allowed(item: CatalogItem) -> None:
    if not permissions_for_item(item)["can_place_order"]:
        raise PermissionError("order_not_authorized")


def assert_quote_allowed(item: CatalogItem) -> None:
    if not permissions_for_item(item)["can_request_quote"]:
        raise PermissionError("quote_not_allowed")