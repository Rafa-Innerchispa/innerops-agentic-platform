"""Derive buyer-visible commercial permissions from catalog rows (no internal costs)."""

from __future__ import annotations

import os
from typing import Any

from inneros_commerce.models import CatalogItem, CommercialStatus


def storefront_launch_mode() -> bool:
    return os.environ.get("INNEROS_COMMERCE_STOREFRONT_MODE", "launch").lower() in (
        "launch",
        "preview",
        "1",
        "true",
    )


def _meta_bool(item: CatalogItem, key: str) -> bool:
    return bool(item.metadata.get(key))


def permissions_for_item(item: CatalogItem) -> dict[str, bool]:
    """Publication / quote / order / checkout flags for API consumers (Codex reads only)."""
    if item.metadata.get("publicar_web") is True:
        public_web = True
    elif storefront_launch_mode():
        public_web = item.commercial_status is not CommercialStatus.INTERNAL
    else:
        public_web = item.metadata.get("publicar_web") is not False
    status = item.commercial_status
    internal = status is CommercialStatus.INTERNAL
    quote_only = status is CommercialStatus.QUOTE_ONLY
    has_price = not item.price_tbd and item.unit_price > 0

    checkout_test = _meta_bool(item, "checkout_test_enabled") or (
        item.checkout_enabled and not _meta_bool(item, "checkout_live_only")
    )
    checkout_live = _meta_bool(item, "checkout_live_enabled") and item.checkout_enabled

    if quote_only or item.metadata.get("solo_cotizacion"):
        checkout_test = False
        checkout_live = False

    if internal and not item.checkout_enabled:
        public_web = False

    can_quote = public_web and not internal and (
        quote_only
        or status in (CommercialStatus.PROPOSAL, CommercialStatus.PILOT, CommercialStatus.APPROVED)
    )
    can_order = public_web and has_price and not quote_only and status in (
        CommercialStatus.APPROVED,
        CommercialStatus.PILOT,
        CommercialStatus.PROPOSAL,
    )
    return {
        "can_publish": public_web,
        "can_request_quote": can_quote,
        "can_place_order": can_order,
        "can_checkout_test": can_order and checkout_test and has_price,
        "can_checkout_live": can_order and checkout_live and has_price,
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
    for key in ("pagina_web", "prioridad", "qué_incluye", "qué_NO_incluye", "proveedor_objetivo"):
        if key in meta:
            payload[key] = meta[key]
    return payload


def storefront_visible(item: CatalogItem) -> bool:
    if item.commercial_status is CommercialStatus.INTERNAL:
        return False
    if item.metadata.get("no_publicar"):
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