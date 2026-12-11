"""Load versioned catalog_approved.json (Revenue Engine 2026-12)."""
from __future__ import annotations

import json
import os
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from inneros_commerce.models import CatalogItem, CommercialStatus, SellerEntity
from inneros_commerce.money import d

_PACKAGE_DIR = Path(__file__).resolve().parent
_DEFAULT_PATH = _PACKAGE_DIR / "data" / "catalog_approved.json"
_SEED_PATH = _PACKAGE_DIR / "data" / "catalog_approved_seed.json"


def catalog_path() -> Path:
    env = os.environ.get("INNEROS_COMMERCE_CATALOG_JSON", "").strip()
    if env:
        return Path(env)
    if _DEFAULT_PATH.is_file():
        return _DEFAULT_PATH
    return _SEED_PATH


def _status(raw: Any) -> CommercialStatus:
    s = str(raw or "proposal").lower().replace(" ", "_")
    mapping = {
        "aprobado": CommercialStatus.APPROVED,
        "approved": CommercialStatus.APPROVED,
        "piloto": CommercialStatus.PILOT,
        "pilot": CommercialStatus.PILOT,
        "propuesta": CommercialStatus.PROPOSAL,
        "proposal": CommercialStatus.PROPOSAL,
        "quote_only": CommercialStatus.QUOTE_ONLY,
        "cotización": CommercialStatus.QUOTE_ONLY,
        "cotizacion": CommercialStatus.QUOTE_ONLY,
        "internal": CommercialStatus.INTERNAL,
        "interno": CommercialStatus.INTERNAL,
        "no_publicar": CommercialStatus.PROPOSAL,
    }
    return mapping.get(s, CommercialStatus.PROPOSAL)


def _seller(raw: Any) -> SellerEntity:
    s = str(raw or "").lower()
    if "pcdoctor" in s or "pc_doctor" in s or s == "ent_pcdoctor":
        return SellerEntity.PCDOCTOR_SA
    return SellerEntity.INNERCHISPA_LLC


def _money(raw: Any, *, price_tbd: bool) -> Decimal:
    if price_tbd or raw is None or raw == "":
        return d("0")
    try:
        return d(str(raw).replace(",", ""))
    except (InvalidOperation, ValueError):
        return d("0")


def _interval(billing_kind: str) -> str | None:
    bk = billing_kind.lower()
    if bk in ("monthly", "month", "mensual"):
        return "month"
    if bk in ("annual", "year", "anual"):
        return "year"
    return None


def _row_to_item(row: dict[str, Any]) -> CatalogItem:
    sku = str(row.get("sku_id") or row.get("sku") or "").strip()
    if not sku:
        raise ValueError("catalog_row_missing_sku")
    price_tbd = bool(row.get("price_tbd")) or str(row.get("precio_publicado", "")).upper() == "TBD"
    billing = str(row.get("billing_kind") or row.get("tipo") or "one_time").lower()
    if row.get("solo_cotizacion"):
        status = CommercialStatus.QUOTE_ONLY
    else:
        status = _status(row.get("commercial_status") or row.get("estado"))
    unit_price = _money(row.get("unit_price") or row.get("precio_publicado"), price_tbd=price_tbd)
    checkout_test = bool(row.get("checkout_test_enabled"))
    checkout_live = bool(row.get("checkout_live_enabled"))
    checkout = bool(row.get("checkout_enabled") or checkout_test or checkout_live)
    if row.get("requiere_aprobacion_owner"):
        checkout = False
    if row.get("stripe_ok") is False:
        checkout = False
    if status in (CommercialStatus.QUOTE_ONLY, CommercialStatus.INTERNAL):
        checkout = False
    if price_tbd or unit_price <= 0:
        checkout = False
    metadata = {
        k: row[k]
        for k in (
            "prioridad",
            "pagina_web",
            "fuente_notion",
            "fuente_precio",
            "provisioning",
            "qué_incluye",
            "qué_NO_incluye",
            "publicar_web",
            "proveedor_objetivo",
            "stripe_ok",
            "datafast_ok",
            "checkout_test_enabled",
            "checkout_live_enabled",
            "solo_cotizacion",
            "linea_negocio",
            "familia_comercial",
        )
        if k in row
    }
    if checkout_test:
        metadata.setdefault("checkout_test_enabled", True)
    if checkout_live:
        metadata.setdefault("checkout_live_enabled", True)
    estado_raw = str(row.get("estado") or row.get("commercial_status") or "").lower()
    if estado_raw.replace(" ", "_") == "no_publicar":
        metadata["no_publicar"] = True
    if row.get("pedido_autorizado") is not None:
        metadata["pedido_autorizado"] = bool(row.get("pedido_autorizado"))
    metadata["estado"] = row.get("estado") or row.get("commercial_status")
    return CatalogItem(
        sku=sku,
        seller_entity=_seller(row.get("seller_entity") or row.get("entidad_vendedora")),
        title=str(row.get("nombre_comercial") or row.get("title") or sku),
        unit_price=unit_price,
        currency=str(row.get("currency") or row.get("moneda") or "USD").upper()[:3],
        inventory=row.get("inventory") if row.get("inventory") is not None else None,
        subscription_interval=_interval(billing),
        commercial_status=status,
        checkout_enabled=checkout,
        price_tbd=price_tbd,
        billing_kind=billing,
        family=(str(row.get("family") or row.get("familia") or row.get("familia_comercial") or "") or None),
        related_sku=(str(row["related_sku"]) if row.get("related_sku") else None),
        metadata=metadata,
    )


def load_catalog_file(path: Path | None = None) -> tuple[dict[str, CatalogItem], dict[str, Any]]:
    p = path or catalog_path()
    raw = json.loads(p.read_text(encoding="utf-8"))
    meta = {
        k: raw[k]
        for k in (
            "catalog_version",
            "schema_version",
            "as_of",
            "project",
            "expected_total_skus",
            "counts",
            "policy",
        )
        if k in raw
    }
    if "skus" in raw and isinstance(raw["skus"], list):
        meta["sku_count"] = len(raw["skus"])
    rows = raw.get("items") or raw.get("skus") or []
    if not isinstance(rows, list):
        raise ValueError("catalog_invalid_items")
    items: dict[str, CatalogItem] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = _row_to_item(row)
        items[item.sku] = item
    return items, meta