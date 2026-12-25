"""Contifico operational workflows beyond the basic billing draft.

This module completes the write-side gaps that the read-only bridge and
``contifico_billing`` did not cover:

* inventory entries/exits/transfers and stock preflight;
* supplier purchase documents;
* customer collections (cobros);
* manual journal entries;
* provisional stock for "invoice before supplier purchase";
* deterministic bank reconciliation helpers for future statement ingestion.

All mutating functions default to ``dry_run=True`` and require an explicit
owner approval plus an idempotency key before touching Contifico.  The HTTP
transport is injected through ``contifico_billing._request`` so tests can
verify payloads without contacting the live ERP.
"""

from __future__ import annotations

import os
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from inneros_core_runtime import contifico_billing as billing
from raphiia_openai import mongo_store

V2_BASE = os.getenv("CONTIFICO_API_V2_BASE", "https://api.contifico.com/sistema/api/v2").rstrip("/")
V1_BASE = os.getenv("CONTIFICO_API_BASE", "https://api.contifico.com/sistema/api/v1").rstrip("/")
PENDING_COL = "contifico_pending_purchases"

ALLOWED_INVENTORY_TYPES = {"ING", "EGR", "TRA"}
ALLOWED_PAYMENT_FORMS = {"EF", "CQ", "TC", "TRA"}
ALLOWED_DOCUMENT_TYPES = {"FAC", "LQC", "PRE", "NCT", "COT", "OCV", "NVE", "DNA"}
DEFAULT_ACCRUAL_DEBIT_CODE = os.getenv("CONTIFICO_ACCRUAL_DEBIT_CODE", "1.1.3.7")
DEFAULT_ACCRUAL_CREDIT_CODE = os.getenv("CONTIFICO_ACCRUAL_CREDIT_CODE", "2.1.3.1.1")
DEFAULT_AP_ACCOUNT_CODE = os.getenv("CONTIFICO_AP_ACCOUNT_CODE", "2.1.3.1.1")


def _now() -> str:
    return datetime.now(ZoneInfo("UTC")).isoformat()


def _today_ec() -> str:
    return datetime.now(ZoneInfo("America/Guayaquil")).strftime("%d/%m/%Y")


def _norm_date(value: Any, *, default: str | None = None) -> str:
    raw = str(value or "").strip()
    if not raw:
        raw = default or _today_ec()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw[:10], fmt).strftime("%d/%m/%Y")
        except ValueError:
            continue
    raise ValueError("date_invalid")


def _dec_str(value: Any, places: int = 6) -> str:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("decimal_invalid") from exc
    if not dec.is_finite():
        raise ValueError("decimal_invalid")
    quant = Decimal(1).scaleb(-places)
    text = format(dec.quantize(quant), "f").rstrip("0").rstrip(".")
    return text or "0"


def _positive(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field}_invalid") from exc
    if not (number > 0):
        raise ValueError(f"{field}_must_be_positive")
    return number


def _v2_request(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    entity_id: str | None = None,
    pos_token: str | None = None,
) -> dict[str, Any]:
    return billing._request(
        method,
        path,
        params=params,
        json_body=json_body,
        api_base=V2_BASE,
        pos_token=pos_token,
        entity_id=entity_id,
    )


def _v1_request(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    return billing._request(
        method,
        path,
        params=params,
        json_body=json_body,
        api_base=V1_BASE,
        entity_id=entity_id,
    )


def _items(response: dict[str, Any]) -> list[dict[str, Any]]:
    data = response.get("data")
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        rows = data.get("results") or data.get("data") or []
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    return []


def _mutation_precheck(
    *,
    action: str,
    entity_id: str | None,
    dry_run: bool,
    owner_approved: bool,
    approved_by: str | None,
    idempotency_key: str | None,
) -> dict[str, Any] | None:
    if dry_run:
        return None
    blocked = billing._entity_standby_block(entity_id)
    if blocked:
        return blocked
    if not owner_approved or not str(approved_by or "").strip():
        return {
            "ok": False,
            "status": "owner_approval_required",
            "error": "owner_approval_required",
            "action": action,
            "hint": "Use dry_run=true for preview or provide owner_approved=true and approved_by.",
        }
    if not str(idempotency_key or "").strip():
        return {
            "ok": False,
            "status": "idempotency_key_required",
            "error": "idempotency_key_required",
            "action": action,
        }
    cached = billing._idempotency_get(str(idempotency_key), entity_id=entity_id)
    if cached and isinstance(cached.get("result"), dict):
        return {**cached["result"], "idempotent": True}
    return None


def _save_idempotent(
    *,
    idempotency_key: str | None,
    entity_id: str | None,
    action: str,
    result: dict[str, Any],
    contifico_id: Any = None,
) -> None:
    if not idempotency_key or not result.get("ok"):
        return
    billing._idempotency_put(
        idempotency_key,
        {
            "action": action,
            "contifico_id": str(contifico_id or result.get("document_id") or result.get("movement_id") or result.get("entry_id") or ""),
            "result": result,
            "created_at": _now(),
        },
        entity_id=entity_id,
    )


def _entity_id(entity_id: str | None) -> str:
    return billing._entity(entity_id).entity_id


def warehouses_list(*, entity_id: str | None = None) -> dict[str, Any]:
    out = _v2_request("GET", "/bodega/", entity_id=entity_id)
    if not out.get("ok"):
        return {**out, "entity_id": _entity_id(entity_id)}
    rows = _items(out)
    return {"ok": True, "entity_id": _entity_id(entity_id), "count": len(rows), "warehouses": rows}


def bank_accounts_list(*, entity_id: str | None = None) -> dict[str, Any]:
    out = _v2_request("GET", "/banco/cuenta/", entity_id=entity_id)
    if not out.get("ok"):
        return {**out, "entity_id": _entity_id(entity_id)}
    rows = _items(out)
    return {"ok": True, "entity_id": _entity_id(entity_id), "count": len(rows), "bank_accounts": rows}


def product_stock(product_id: str, *, entity_id: str | None = None) -> dict[str, Any]:
    pid = str(product_id or "").strip()
    if not pid:
        return {"ok": False, "error": "product_id_required"}
    out = _v2_request("GET", f"/producto/{pid}/stock/", entity_id=entity_id)
    if not out.get("ok"):
        return {**out, "product_id": pid}
    rows = out.get("data") if isinstance(out.get("data"), list) else _items(out)
    stocks: list[dict[str, Any]] = []
    total = 0.0
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            qty = float(row.get("cantidad") or 0)
        except (TypeError, ValueError):
            qty = 0.0
        total += qty
        stocks.append(
            {
                "bodega_id": row.get("bodega_id"),
                "bodega_nombre": row.get("bodega_nombre"),
                "cantidad": qty,
            }
        )
    return {"ok": True, "entity_id": _entity_id(entity_id), "product_id": pid, "total": round(total, 6), "stocks": stocks}


def _stock_in_warehouse(product_id: str, bodega_id: str, *, entity_id: str | None = None) -> dict[str, Any]:
    stock = product_stock(product_id, entity_id=entity_id)
    if not stock.get("ok"):
        return stock
    for row in stock.get("stocks") or []:
        if str(row.get("bodega_id")) == str(bodega_id):
            return {"ok": True, "cantidad": float(row.get("cantidad") or 0), "stock": stock}
    return {"ok": True, "cantidad": 0.0, "stock": stock}


def _default_warehouse(entity_id: str | None = None) -> dict[str, Any] | None:
    listed = warehouses_list(entity_id=entity_id)
    if not listed.get("ok"):
        return None
    rows = listed.get("warehouses") or []
    for row in rows:
        if str(row.get("codigo") or "").upper() == "BOD001" or str(row.get("nombre") or "").lower() == "bodega principal":
            return row
    return rows[0] if rows else None


def _account_lookup(query: str, *, entity_id: str | None = None) -> dict[str, Any]:
    """Resolve a Contifico chart account by code or exact name from local mirror."""
    needle = str(query or "").strip()
    if not needle:
        return {"ok": False, "error": "account_query_required"}
    try:
        db = mongo_store.get_db()
        doc = db["contifico_mirror"].find_one(
            {"contifico_entity_id": _entity_id(entity_id), "resource": "cuentas_contables"}
        ) or db["contifico_mirror"].find_one({"resource": "cuentas_contables"}) or {}
        rows = [row for row in (doc.get("items") or []) if isinstance(row, dict)]
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "account_mirror_unavailable", "detail": str(exc)}
    q = needle.lower()
    by_code = [row for row in rows if str(row.get("codigo") or "").strip().lower() == q]
    by_name = [row for row in rows if str(row.get("nombre") or "").strip().lower() == q]
    match = (by_code or by_name or [None])[0]
    if not match:
        return {"ok": False, "error": "account_not_found", "query": needle}
    return {
        "ok": True,
        "account_id": str(match.get("id") or ""),
        "codigo": match.get("codigo"),
        "nombre": match.get("nombre"),
    }


def _normalize_inventory_details(detalles: list[dict[str, Any]], tipo: str) -> list[dict[str, Any]]:
    if not isinstance(detalles, list) or not detalles:
        raise ValueError("details_required")
    normalized: list[dict[str, Any]] = []
    for raw in detalles:
        if not isinstance(raw, dict):
            raise ValueError("detail_must_be_object")
        pid = str(raw.get("producto_id") or raw.get("product_id") or "").strip()
        if not pid:
            raise ValueError("product_id_required")
        qty = _positive(raw.get("cantidad", raw.get("quantity")), "cantidad")
        item: dict[str, Any] = {
            "producto_id": pid,
            "cantidad": _dec_str(qty),
        }
        raw_price = raw.get("precio", raw.get("price", raw.get("costo_unitario")))
        if tipo == "ING" and raw_price is None:
            raise ValueError("inventory_entry_price_required")
        if raw_price is not None:
            try:
                price = float(raw_price)
            except (TypeError, ValueError) as exc:
                raise ValueError("price_invalid") from exc
            if price < 0:
                raise ValueError("price_invalid")
            item["precio"] = _dec_str(price)
        for key in ("serie", "edicion", "codigo_interno"):
            if raw.get(key) not in (None, ""):
                item[key] = raw[key]
        normalized.append(item)
    return normalized


def inventory_movement_create(
    *,
    tipo: str,
    fecha: str | None,
    bodega_id: str,
    descripcion: str,
    detalles: list[dict[str, Any]],
    codigo: str | None = None,
    pos: str | None = None,
    bodega_destino_id: str | None = None,
    generar_asiento: bool = False,
    dry_run: bool = True,
    owner_approved: bool = False,
    approved_by: str | None = None,
    idempotency_key: str | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    """Create an inventory movement (ING/EGR/TRA) with a safe preview."""
    movement_type = str(tipo or "").strip().upper()
    if movement_type not in ALLOWED_INVENTORY_TYPES:
        return {"ok": False, "error": "inventory_type_invalid", "allowed": sorted(ALLOWED_INVENTORY_TYPES)}
    bodega = str(bodega_id or "").strip()
    if not bodega:
        return {"ok": False, "error": "bodega_id_required"}
    description = str(descripcion or "").strip()
    if not description:
        return {"ok": False, "error": "descripcion_required"}
    try:
        details = _normalize_inventory_details(detalles, movement_type)
        date_value = _norm_date(fecha)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    pos_token = str(pos or "").strip()
    if movement_type == "TRA":
        if not str(bodega_destino_id or "").strip():
            return {"ok": False, "error": "bodega_destino_id_required_for_transfer"}
        if str(bodega_destino_id) == bodega:
            return {"ok": False, "error": "transfer_warehouses_must_differ"}
        if not pos_token:
            pos_token = billing._resolve_pos_body_token(entity_id)
        if not pos_token:
            return {"ok": False, "error": "contifico_pos_token_missing"}
    elif not pos_token:
        pos_token = billing._resolve_pos_body_token(entity_id)

    body: dict[str, Any] = {
        "tipo": movement_type,
        "fecha": date_value,
        "bodega_id": bodega,
        "descripcion": description[:500],
        "detalles": details,
        "generar_asiento": bool(generar_asiento),
    }
    if codigo:
        body["codigo"] = str(codigo)[:16]
    if pos_token:
        body["pos"] = pos_token
    if bodega_destino_id:
        body["bodega_destino_id"] = str(bodega_destino_id)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "entity_id": _entity_id(entity_id),
            "action": "inventory.movement.create",
            "payload": body,
            "totals": {"lines": len(details)},
        }

    precheck = _mutation_precheck(
        action="inventory.movement.create",
        entity_id=entity_id,
        dry_run=dry_run,
        owner_approved=owner_approved,
        approved_by=approved_by,
        idempotency_key=idempotency_key,
    )
    if precheck:
        return precheck

    out = _v2_request("POST", "/movimiento-inventario/", json_body=body, entity_id=entity_id)
    billing._audit(
        "inventory.movement.create",
        {"tipo": movement_type, "bodega_id": bodega, "lines": len(details), "entity_id": _entity_id(entity_id)},
        out,
    )
    if not out.get("ok"):
        return {**out, "entity_id": _entity_id(entity_id)}
    data = out.get("data") if isinstance(out.get("data"), dict) else {}
    movement_id = data.get("id") or data.get("id_integracion")
    result = {
        "ok": True,
        "entity_id": _entity_id(entity_id),
        "movement_id": movement_id,
        "movement_code": data.get("codigo"),
        "tipo": data.get("tipo") or movement_type,
        "estado": data.get("estado"),
        "generar_asiento": data.get("generar_asiento", bool(generar_asiento)),
        "contifico_response": data,
    }
    _save_idempotent(idempotency_key=idempotency_key, entity_id=entity_id, action="inventory.movement.create", result=result, contifico_id=movement_id)
    return result


def _stock_shortfalls(
    *,
    lines: list[dict[str, Any]],
    bodega_id: str,
    entity_id: str | None = None,
) -> dict[str, Any]:
    shortfalls: list[dict[str, Any]] = []
    checked: list[dict[str, Any]] = []
    for raw in lines or []:
        if not isinstance(raw, dict):
            continue
        pid = str(raw.get("producto_id") or raw.get("product_id") or "").strip()
        if not pid:
            continue
        try:
            needed = float(raw.get("cantidad", raw.get("quantity", 0)) or 0)
        except (TypeError, ValueError):
            return {"ok": False, "error": "cantidad_invalid", "product_id": pid}
        if needed <= 0:
            continue
        stock = _stock_in_warehouse(pid, bodega_id, entity_id=entity_id)
        if not stock.get("ok"):
            return {"ok": False, "error": "stock_lookup_failed", "product_id": pid, "detail": stock}
        available = float(stock.get("cantidad") or 0)
        checked.append({"producto_id": pid, "needed": needed, "available": available})
        shortfall = round(max(0.0, needed - available), 6)
        if shortfall > 0:
            # Never reuse the customer sale price as purchase cost.  A
            # provisional inventory entry needs an explicit acquisition cost.
            cost = raw.get("costo_unitario", raw.get("costo"))
            shortfalls.append(
                {
                    "producto_id": pid,
                    "cantidad_requerida": needed,
                    "cantidad_disponible": available,
                    "cantidad_faltante": shortfall,
                    "costo_unitario": float(cost) if cost not in (None, "") else None,
                }
            )
    return {"ok": True, "checked": checked, "shortfalls": shortfalls}


def ensure_stock_for_lines(
    *,
    lines: list[dict[str, Any]],
    bodega_id: str | None = None,
    fecha: str | None = None,
    descripcion: str = "",
    post_accrual: bool = True,
    accrual_debit_account_id: str | None = None,
    accrual_credit_account_id: str | None = None,
    dry_run: bool = True,
    owner_approved: bool = False,
    approved_by: str | None = None,
    idempotency_key: str | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    """Provision stock via a provisional inventory entry when lines are short.

    The movement is intentionally an ING with ``generar_asiento=False``: it
    makes the units available for sale without pretending that a supplier
    invoice already exists.  The pending purchase record keeps the commercial
    reference for later completion/reconciliation.
    """
    bodega = str(bodega_id or "").strip()
    if not bodega:
        warehouse = _default_warehouse(entity_id)
        if not warehouse:
            return {"ok": False, "error": "warehouse_not_found"}
        bodega = str(warehouse.get("id") or "")
    preflight = _stock_shortfalls(lines=lines, bodega_id=bodega, entity_id=entity_id)
    if not preflight.get("ok"):
        return preflight
    shortfalls = preflight.get("shortfalls") or []
    if not shortfalls:
        return {"ok": True, "dry_run": dry_run, "entity_id": _entity_id(entity_id), "bodega_id": bodega, "shortfalls": [], "provision_needed": False}
    missing_cost = [row["producto_id"] for row in shortfalls if row.get("costo_unitario") is None]
    if missing_cost:
        return {
            "ok": False,
            "error": "pre_purchase_cost_required",
            "products_missing_cost": missing_cost,
            "shortfalls": shortfalls,
            "hint": "Indique costo_unitario por producto; no se inventa un costo para un movimiento contable.",
        }
    details = [
        {"producto_id": row["producto_id"], "cantidad": row["cantidad_faltante"], "precio": row["costo_unitario"]}
        for row in shortfalls
    ]
    expected_total = round(sum(float(x["cantidad"]) * float(x["precio"]) for x in details), 2)
    accrual_accounts: dict[str, str] | None = None
    if post_accrual and expected_total > 0:
        debit = str(accrual_debit_account_id or "").strip()
        credit = str(accrual_credit_account_id or "").strip()
        if not debit:
            debit = str((_account_lookup(DEFAULT_ACCRUAL_DEBIT_CODE, entity_id=entity_id) or {}).get("account_id") or "")
        if not credit:
            credit = str((_account_lookup(DEFAULT_ACCRUAL_CREDIT_CODE, entity_id=entity_id) or {}).get("account_id") or "")
        if not debit or not credit:
            return {
                "ok": False,
                "error": "accrual_accounts_unavailable",
                "debit_account_id": debit or None,
                "credit_account_id": credit or None,
                "shortfalls": shortfalls,
            }
        accrual_accounts = {"debit_account_id": debit, "credit_account_id": credit}
    movement = inventory_movement_create(
        tipo="ING",
        fecha=fecha,
        bodega_id=bodega,
        descripcion=descripcion or "Provisión de stock para facturación antes de compra",
        detalles=details,
        generar_asiento=False,
        dry_run=dry_run,
        owner_approved=owner_approved,
        approved_by=approved_by,
        idempotency_key=idempotency_key,
        entity_id=entity_id,
    )
    if not movement.get("ok"):
        return {**movement, "shortfalls": shortfalls, "bodega_id": bodega}
    result = {
        "ok": True,
        "dry_run": dry_run,
        "entity_id": _entity_id(entity_id),
        "bodega_id": bodega,
        "shortfalls": shortfalls,
        "provision_needed": True,
        "movement": movement,
        "pending_purchase_id": None,
        "expected_total": expected_total,
    }
    accrual_result: dict[str, Any] | None = None
    if accrual_accounts and expected_total > 0:
        accrual_result = journal_entry_create(
            fecha=fecha,
            glosa=f"Causación compra pendiente por facturación anticipada: {descripcion or 'provisión de stock'}",
            detalles=[
                {"cuenta_id": accrual_accounts["debit_account_id"], "tipo": "D", "valor": expected_total},
                {"cuenta_id": accrual_accounts["credit_account_id"], "tipo": "H", "valor": expected_total},
            ],
            dry_run=dry_run,
            owner_approved=owner_approved,
            approved_by=approved_by,
            idempotency_key=(f"{idempotency_key}:accrual" if idempotency_key else None),
            entity_id=entity_id,
        )
        result["accrual"] = accrual_result
        if not accrual_result.get("ok"):
            result["ok"] = False
            result["error"] = "accrual_failed"
    if not dry_run and idempotency_key:
        pending_id = f"pending:{_entity_id(entity_id)}:{idempotency_key}"
        record = {
            "_id": pending_id,
            "entity_id": _entity_id(entity_id),
            "idempotency_key": idempotency_key,
            "status": "provisioned",
            "bodega_id": bodega,
            "lines": details,
            "shortfalls": shortfalls,
            "expected_total": expected_total,
            "movement_id": movement.get("movement_id"),
            "accrual_entry_id": (accrual_result or {}).get("entry_id") if isinstance(accrual_result, dict) else None,
            "created_at": _now(),
            "updated_at": _now(),
        }
        try:
            mongo_store.get_db()[PENDING_COL].update_one({"_id": pending_id}, {"$set": record}, upsert=True)
            result["pending_purchase_id"] = pending_id
        except Exception as exc:  # noqa: BLE001
            result["pending_purchase_record_error"] = str(exc)
    return result


def _party_block(persona_id: str, *, entity_id: str | None = None) -> dict[str, Any]:
    pid = str(persona_id or "").strip()
    if not pid:
        raise ValueError("persona_id_required")
    got = _v2_request("GET", f"/persona/{pid}/", entity_id=entity_id)
    if not got.get("ok"):
        raise ValueError("persona_unavailable")
    row = got.get("data") if isinstance(got.get("data"), dict) else {}
    if not row:
        raise ValueError("persona_unavailable")
    ruc = str(row.get("ruc") or "")
    cedula = str(row.get("cedula") or "")
    return {
        "ruc": ruc,
        "cedula": cedula,
        "razon_social": str(row.get("razon_social") or ""),
        "telefonos": str(row.get("telefonos") or ""),
        "direccion": str(row.get("direccion") or ""),
        "tipo": str(row.get("tipo") or ("J" if len(ruc) == 13 else "N")),
        "email": str(row.get("email") or ""),
        "es_extranjero": bool(row.get("es_extranjero")),
    }


def _document_detail_lines(calc_lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    for line in calc_lines:
        details.append(
            {
                "producto_id": line.get("producto_id"),
                "cantidad": float(line.get("cantidad") or 0),
                "precio": float(line.get("precio") or 0),
                "porcentaje_iva": int(line.get("porcentaje_iva") or 0),
                "porcentaje_descuento": float(line.get("porcentaje_descuento") or 0),
                "base_cero": float(line.get("base_cero") or 0),
                "base_gravable": float(line.get("base_gravable") or 0),
                "base_no_gravable": float(line.get("base_no_gravable") or 0),
                "valor_ice": float(line.get("valor_ice") or 0),
                "descripcion": line.get("producto_nombre") or "Servicio",
            }
        )
    return details


def purchase_document_create(
    *,
    persona_id: str,
    lines: list[dict[str, Any]],
    documento: str,
    fecha_emision: str | None = None,
    autorizacion: str | None = None,
    descripcion: str = "",
    referencia: str | None = None,
    tipo_documento: str = "FAC",
    estado: str = "P",
    electronico: bool = False,
    documento_relacionado_id: str | None = None,
    dry_run: bool = True,
    owner_approved: bool = False,
    approved_by: str | None = None,
    idempotency_key: str | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    """Register a supplier purchase document (tipo_registro=PRO) in Contifico v2."""
    doc_type = str(tipo_documento or "FAC").upper()
    if doc_type not in ALLOWED_DOCUMENT_TYPES:
        return {"ok": False, "error": "document_type_invalid", "allowed": sorted(ALLOWED_DOCUMENT_TYPES)}
    doc_number = str(documento or "").strip()
    if not doc_number:
        return {"ok": False, "error": "supplier_document_number_required"}
    try:
        calc = billing._calc_iva_lines(lines or [])
        party = _party_block(persona_id, entity_id=entity_id)
        date_value = _norm_date(fecha_emision)
        pos_token = billing._resolve_pos_body_token(entity_id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not pos_token:
        return {"ok": False, "error": "contifico_pos_token_missing"}

    body: dict[str, Any] = {
        "pos": pos_token,
        "fecha_emision": date_value,
        "tipo_registro": "PRO",
        "tipo_documento": doc_type,
        "documento": doc_number[:17],
        "autorizacion": str(autorizacion or ""),
        "referencia": str(referencia or doc_number)[:300],
        "descripcion": (descripcion or f"Compra proveedor {doc_number}")[:500],
        "estado": str(estado or "P")[:1],
        "electronico": bool(electronico),
        "persona": party,
        "subtotal_0": f"{float(calc.get('base_cero', 0.0)):.2f}",
        "subtotal_12": f"{float(calc.get('base_gravable', 0.0)):.2f}",
        "iva": f"{float(calc.get('iva', 0.0)):.2f}",
        "ice": "0.00",
        "servicio": "0.00",
        "total": f"{float(calc.get('total', 0.0)):.2f}",
        "detalles": _document_detail_lines(calc["lines"]),
    }
    if documento_relacionado_id:
        body["documento_relacionado_id"] = str(documento_relacionado_id)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "entity_id": _entity_id(entity_id),
            "action": "purchase.document.create",
            "payload": body,
            "totals": {"subtotal": calc["subtotal"], "iva": calc["iva"], "total": calc["total"]},
        }

    precheck = _mutation_precheck(
        action="purchase.document.create",
        entity_id=entity_id,
        dry_run=dry_run,
        owner_approved=owner_approved,
        approved_by=approved_by,
        idempotency_key=idempotency_key,
    )
    if precheck:
        return precheck
    out = _v2_request("POST", "/documento/", json_body=body, entity_id=entity_id)
    billing._audit(
        "purchase.document.create",
        {"persona_id": persona_id, "documento": doc_number, "lines": len(lines or []), "entity_id": _entity_id(entity_id)},
        out,
    )
    if not out.get("ok"):
        return {**out, "entity_id": _entity_id(entity_id)}
    data = out.get("data") if isinstance(out.get("data"), dict) else {}
    doc_id = data.get("id") or data.get("id_integracion")
    result = {
        "ok": True,
        "entity_id": _entity_id(entity_id),
        "document_id": doc_id,
        "document_type": doc_type,
        "document_number": data.get("documento") or doc_number,
        "estado": data.get("estado"),
        "totals": {"subtotal": calc["subtotal"], "iva": calc["iva"], "total": calc["total"]},
        "contifico_response": {k: data.get(k) for k in ("id", "documento", "estado", "iva", "total", "persona_id")},
    }
    _save_idempotent(idempotency_key=idempotency_key, entity_id=entity_id, action="purchase.document.create", result=result, contifico_id=doc_id)
    return result


def pending_purchase_complete(
    *,
    pending_purchase_id: str | None = None,
    idempotency_key: str | None = None,
    persona_id: str,
    documento: str,
    fecha_emision: str | None = None,
    autorizacion: str | None = None,
    descripcion: str = "",
    referencia: str | None = None,
    lines: list[dict[str, Any]] | None = None,
    dry_run: bool = True,
    owner_approved: bool = False,
    approved_by: str | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    """Complete a provisional purchase with the actual supplier document.

    The stock entry was already created provisionally.  This records the
    supplier document and reports any cost difference; it does not silently
    post an adjustment journal entry when amounts differ.
    """
    db = mongo_store.get_db()
    record = None
    if pending_purchase_id:
        record = db[PENDING_COL].find_one({"_id": pending_purchase_id})
    elif idempotency_key:
        record = db[PENDING_COL].find_one({"idempotency_key": idempotency_key, "entity_id": _entity_id(entity_id)})
    if not record:
        return {"ok": False, "error": "pending_purchase_not_found"}
    if record.get("status") == "completed":
        return {"ok": True, "already_completed": True, "pending_purchase_id": record.get("_id"), "supplier_document_id": record.get("supplier_document_id")}
    purchase_lines = lines or [
        {
            "producto_id": row.get("producto_id"),
            "cantidad": row.get("cantidad"),
            "precio": row.get("precio"),
            "porcentaje_iva": row.get("porcentaje_iva", 15),
        }
        for row in (record.get("lines") or [])
    ]
    result = purchase_document_create(
        persona_id=persona_id,
        lines=purchase_lines,
        documento=documento,
        fecha_emision=fecha_emision,
        autorizacion=autorizacion,
        descripcion=descripcion or f"Compra {documento}",
        referencia=referencia or record.get("idempotency_key"),
        dry_run=dry_run,
        owner_approved=owner_approved,
        approved_by=approved_by,
        idempotency_key=(f"{idempotency_key}:purchase" if idempotency_key else None),
        entity_id=entity_id,
    )
    if not result.get("ok"):
        return {**result, "pending_purchase_id": record.get("_id")}
    actual_total = float((result.get("totals") or {}).get("total") or 0.0)
    expected_total = float(record.get("expected_total") or 0.0)
    delta = round(actual_total - expected_total, 2)
    status = "completed" if abs(delta) <= 0.01 else "cost_adjustment_required"
    if not dry_run:
        db[PENDING_COL].update_one(
            {"_id": record.get("_id")},
            {
                "$set": {
                    "status": status,
                    "supplier_document_id": result.get("document_id"),
                    "supplier_document_number": result.get("document_number"),
                    "actual_total": actual_total,
                    "cost_delta": delta,
                    "updated_at": _now(),
                }
            },
        )
    return {
        "ok": True,
        "dry_run": dry_run,
        "pending_purchase_id": record.get("_id"),
        "status": status,
        "supplier_document": result,
        "expected_total": expected_total,
        "actual_total": actual_total,
        "cost_delta": delta,
        "cost_adjustment_required": status == "cost_adjustment_required",
    }


def invoice_with_pre_purchase(
    *,
    persona_id: str,
    lines: list[dict[str, Any]],
    allow_pre_purchase: bool = False,
    bodega_id: str | None = None,
    descripcion: str = "",
    post_accrual: bool = True,
    accrual_debit_account_id: str | None = None,
    accrual_credit_account_id: str | None = None,
    dry_run: bool = True,
    owner_approved: bool = False,
    approved_by: str | None = None,
    idempotency_key: str | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    """Invoice a customer, optionally provisioning missing stock first.

    ``lines`` may include ``costo_unitario`` for products that are short.  The
    wrapper refuses to guess a cost and refuses to emit unless the normal
    Contifico fiscal flag/approval gates pass.
    """
    bodega = str(bodega_id or "").strip()
    if not bodega:
        warehouse = _default_warehouse(entity_id)
        if not warehouse:
            return {"ok": False, "error": "warehouse_not_found"}
        bodega = str(warehouse.get("id") or "")
    preflight = _stock_shortfalls(lines=lines, bodega_id=bodega, entity_id=entity_id)
    if not preflight.get("ok"):
        return preflight
    shortfalls = preflight.get("shortfalls") or []
    if shortfalls and not allow_pre_purchase:
        return {
            "ok": False,
            "error": "stock_insufficient",
            "entity_id": _entity_id(entity_id),
            "bodega_id": bodega,
            "shortfalls": shortfalls,
            "hint": "Reabastezca o use allow_pre_purchase=true con costo_unitario explícito.",
        }
    if shortfalls and allow_pre_purchase:
        missing_cost = [row["producto_id"] for row in shortfalls if row.get("costo_unitario") is None]
        if missing_cost:
            return {"ok": False, "error": "pre_purchase_cost_required", "products_missing_cost": missing_cost, "shortfalls": shortfalls}
    if not dry_run and os.getenv("CONTIFICO_FISCAL_EMIT_ENABLED", "0").strip().lower() not in {"1", "true", "yes"}:
        return {"ok": False, "status": "owner_approval_required", "error": "CONTIFICO_FISCAL_EMIT_ENABLED not set"}

    provision = None
    if shortfalls:
        provision = ensure_stock_for_lines(
            lines=lines,
            bodega_id=bodega,
            descripcion=descripcion or "Provisión de stock para facturación antes de compra",
            post_accrual=post_accrual,
            accrual_debit_account_id=accrual_debit_account_id,
            accrual_credit_account_id=accrual_credit_account_id,
            dry_run=dry_run,
            owner_approved=owner_approved,
            approved_by=approved_by,
            idempotency_key=(f"{idempotency_key}:stock" if idempotency_key else None),
            entity_id=entity_id,
        )
        if not provision.get("ok"):
            return {**provision, "shortfalls": shortfalls}
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "entity_id": _entity_id(entity_id),
            "bodega_id": bodega,
            "shortfalls": shortfalls,
            "stock_provision": provision,
            "invoice_ready": not shortfalls or bool(provision and provision.get("ok")),
            "hint": "Vista previa; la factura se emite con dry_run=false, aprobación e idempotencia.",
        }
    invoice = billing.invoice_create(
        persona_id=persona_id,
        lines=lines,
        owner_approved=owner_approved,
        approved_by=approved_by,
        idempotency_key=(f"{idempotency_key}:invoice" if idempotency_key else None),
        dry_run=False,
        entity_id=entity_id,
    )
    return {
        "ok": bool(invoice.get("ok")),
        "entity_id": _entity_id(entity_id),
        "stock_provision": provision,
        "invoice": invoice,
    }


def payment_create(
    *,
    document_id: str,
    forma_cobro: str,
    monto: float,
    fecha: str | None = None,
    tipo_ping: str | None = None,
    numero_cheque: str | None = None,
    cuenta_bancaria_id: str | None = None,
    numero_comprobante: str | None = None,
    lote: str | None = None,
    dry_run: bool = True,
    owner_approved: bool = False,
    approved_by: str | None = None,
    idempotency_key: str | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    """Register a customer collection (cobro) on an existing sales document."""
    did = str(document_id or "").strip()
    if not did:
        return {"ok": False, "error": "document_id_required"}
    form = str(forma_cobro or "").strip().upper()
    if form not in ALLOWED_PAYMENT_FORMS:
        return {"ok": False, "error": "payment_form_invalid", "allowed": sorted(ALLOWED_PAYMENT_FORMS)}
    if form == "TC" and not str(tipo_ping or "").strip():
        return {"ok": False, "error": "tipo_ping_required_for_card"}
    try:
        amount = _positive(monto, "monto")
        date_value = _norm_date(fecha)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    body: dict[str, Any] = {"forma_cobro": form, "monto": float(amount), "fecha": date_value}
    for key, value in (
        ("tipo_ping", tipo_ping),
        ("numero_cheque", numero_cheque),
        ("cuenta_bancaria_id", cuenta_bancaria_id),
        ("numero_comprobante", numero_comprobante),
        ("lote", lote),
    ):
        if value not in (None, ""):
            body[key] = value
    if dry_run:
        return {"ok": True, "dry_run": True, "entity_id": _entity_id(entity_id), "action": "payment.create", "document_id": did, "payload": body}
    precheck = _mutation_precheck(
        action="payment.create", entity_id=entity_id, dry_run=dry_run,
        owner_approved=owner_approved, approved_by=approved_by, idempotency_key=idempotency_key,
    )
    if precheck:
        return precheck
    doc = _v2_request("GET", f"/documento/{did}/", entity_id=entity_id)
    if not doc.get("ok"):
        return {**doc, "error": "document_unavailable"}
    doc_data = doc.get("data") if isinstance(doc.get("data"), dict) else {}
    if str(doc_data.get("tipo_registro") or "").upper() == "PRO":
        return {"ok": False, "error": "supplier_document_requires_payable_flow", "hint": "Para pagos a proveedores use asiento contable o el flujo de cuentas por pagar."}
    out = _v2_request("POST", f"/documento/{did}/cobro/", json_body=body, entity_id=entity_id)
    billing._audit("payment.create", {"document_id": did, "forma_cobro": form, "monto": amount, "entity_id": _entity_id(entity_id)}, out)
    if not out.get("ok"):
        return {**out, "entity_id": _entity_id(entity_id)}
    data = out.get("data") if isinstance(out.get("data"), dict) else {}
    payment_id = data.get("id") or data.get("id_integracion")
    result = {"ok": True, "entity_id": _entity_id(entity_id), "document_id": did, "payment_id": payment_id, "monto": amount, "forma_cobro": form, "contifico_response": data}
    _save_idempotent(idempotency_key=idempotency_key, entity_id=entity_id, action="payment.create", result=result, contifico_id=payment_id)
    return result


def supplier_payment_create(
    *,
    monto: float,
    cuenta_bancaria_id: str | None = None,
    cuenta_bancaria_nombre: str | None = None,
    fecha: str | None = None,
    glosa: str | None = None,
    cuenta_por_pagar_id: str | None = None,
    dry_run: bool = True,
    owner_approved: bool = False,
    approved_by: str | None = None,
    idempotency_key: str | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    """Register a supplier payment as a balanced AP/bank journal entry.

    Contifico's public API exposes customer collections (cobros) directly but
    not an equivalent supplier-payment endpoint.  The safe, auditable path is a
    journal entry: debit Accounts Payable / credit Bank.
    """
    try:
        amount = _positive(monto, "monto")
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    banks = bank_accounts_list(entity_id=entity_id)
    if not banks.get("ok"):
        return {**banks, "error": "bank_accounts_unavailable"}
    rows = banks.get("bank_accounts") or []
    bank = None
    if cuenta_bancaria_id:
        bank = next((row for row in rows if str(row.get("id")) == str(cuenta_bancaria_id)), None)
    elif cuenta_bancaria_nombre:
        needle = str(cuenta_bancaria_nombre).strip().lower()
        bank = next((row for row in rows if needle in str(row.get("nombre") or "").lower() or needle in str(row.get("nombre_banco") or "").lower()), None)
    if not bank:
        return {"ok": False, "error": "bank_account_not_found", "available": [{"id": row.get("id"), "nombre": row.get("nombre"), "numero": row.get("numero")} for row in rows]}
    bank_account = _account_lookup(str(bank.get("cuenta_contable") or bank.get("nombre") or ""), entity_id=entity_id)
    if not bank_account.get("ok"):
        return {"ok": False, "error": "bank_accounting_account_not_found", "bank": bank}
    if cuenta_por_pagar_id:
        ap_account = {"ok": True, "account_id": str(cuenta_por_pagar_id)}
    else:
        ap_account = _account_lookup(DEFAULT_AP_ACCOUNT_CODE, entity_id=entity_id)
    if not ap_account.get("ok"):
        return {"ok": False, "error": "accounts_payable_account_not_found", "detail": ap_account}
    entry = journal_entry_create(
        fecha=fecha,
        glosa=glosa or f"Pago a proveedor desde {bank.get('nombre') or 'cuenta bancaria'}",
        detalles=[
            {"cuenta_id": ap_account["account_id"], "tipo": "D", "valor": amount},
            {"cuenta_id": bank_account["account_id"], "tipo": "H", "valor": amount},
        ],
        dry_run=dry_run,
        owner_approved=owner_approved,
        approved_by=approved_by,
        idempotency_key=idempotency_key,
        entity_id=entity_id,
    )
    return {
        "ok": bool(entry.get("ok")),
        "entity_id": _entity_id(entity_id),
        "supplier_payment": entry,
        "bank_account": {"id": bank.get("id"), "nombre": bank.get("nombre"), "cuenta_contable": bank.get("cuenta_contable")},
        "accounts_payable_account": ap_account,
        "bank_accounting_account": bank_account,
    }


def journal_entry_create(
    *,
    fecha: str | None,
    glosa: str,
    detalles: list[dict[str, Any]],
    pos_token: str | None = None,
    gasto_no_deducible: bool = False,
    prefijo: str = "ASI",
    dry_run: bool = True,
    owner_approved: bool = False,
    approved_by: str | None = None,
    idempotency_key: str | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    """Create a balanced manual accounting journal entry."""
    text = str(glosa or "").strip()
    if not text:
        return {"ok": False, "error": "glosa_required"}
    if not isinstance(detalles, list) or len(detalles) < 2:
        return {"ok": False, "error": "journal_details_min_two_required"}
    normalized: list[dict[str, Any]] = []
    debit = Decimal("0")
    credit = Decimal("0")
    for raw in detalles:
        if not isinstance(raw, dict):
            return {"ok": False, "error": "journal_detail_must_be_object"}
        cuenta = str(raw.get("cuenta_id") or "").strip()
        if not cuenta:
            return {"ok": False, "error": "cuenta_id_required"}
        kind = str(raw.get("tipo") or "").strip().upper()
        if kind not in {"D", "H"}:
            return {"ok": False, "error": "journal_detail_type_invalid", "allowed": ["D", "H"]}
        try:
            value = _positive(raw.get("valor"), "valor")
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
        if kind == "D":
            debit += amount
        else:
            credit += amount
        item: dict[str, Any] = {"cuenta_id": cuenta, "tipo": kind, "valor": float(amount)}
        if raw.get("centro_costo_id"):
            item["centro_costo_id"] = str(raw["centro_costo_id"])
        normalized.append(item)
    if debit != credit:
        return {"ok": False, "error": "journal_not_balanced", "debit": float(debit), "credit": float(credit), "difference": float(debit - credit)}
    try:
        date_value = _norm_date(fecha)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    pos = str(pos_token or "").strip() or billing._resolve_pos_body_token(entity_id)
    body = {
        "fecha": date_value,
        "glosa": text[:500],
        "gasto_no_deducible": bool(gasto_no_deducible),
        "prefijo": str(prefijo or "ASI")[:3],
        "detalles": normalized,
    }
    if dry_run:
        return {"ok": True, "dry_run": True, "entity_id": _entity_id(entity_id), "action": "journal.create", "payload": body, "totals": {"debit": float(debit), "credit": float(credit)}}
    precheck = _mutation_precheck(
        action="journal.create", entity_id=entity_id, dry_run=dry_run,
        owner_approved=owner_approved, approved_by=approved_by, idempotency_key=idempotency_key,
    )
    if precheck:
        return precheck
    params = {"pos": pos} if pos else None
    out = _v1_request("POST", "/contabilidad/asiento/", params=params, json_body=body, entity_id=entity_id)
    billing._audit("journal.create", {"glosa": text[:120], "lines": len(normalized), "debit": float(debit), "entity_id": _entity_id(entity_id)}, out)
    if not out.get("ok"):
        return {**out, "entity_id": _entity_id(entity_id)}
    data = out.get("data") if isinstance(out.get("data"), dict) else {}
    entry_id = data.get("id") or data.get("id_integracion")
    result = {"ok": True, "entity_id": _entity_id(entity_id), "entry_id": entry_id, "totals": {"debit": float(debit), "credit": float(credit)}, "contifico_response": data}
    _save_idempotent(idempotency_key=idempotency_key, entity_id=entity_id, action="journal.create", result=result, contifico_id=entry_id)
    return result


def _parse_iso_date(value: Any) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw[:10], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _direction(value: Any) -> str | None:
    raw = str(value or "").strip().lower()
    if raw in {"c", "cr", "credito", "crédito", "credit", "e", "entrada", "ingreso", "in", "deposito", "depósito"}:
        return "in"
    if raw in {"d", "db", "debito", "débito", "debit", "s", "salida", "egreso", "out", "retiro", "cargo"}:
        return "out"
    return None


def _norm_bank_row(row: dict[str, Any], *, source: str) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    date_value = _parse_iso_date(
        row.get("fecha")
        or row.get("fecha_emision")
        or row.get("transaction_date")
        or row.get("date")
    )
    amount_raw = row.get("monto", row.get("amount", row.get("total")))
    if amount_raw in (None, ""):
        details = row.get("detalles") or []
        if isinstance(details, list) and details and isinstance(details[0], dict):
            amount_raw = details[0].get("monto")
    try:
        amount = abs(float(amount_raw))
    except (TypeError, ValueError):
        return None
    if not date_value or amount <= 0:
        return None
    direction = _direction(row.get("tipo") or row.get("direccion") or row.get("direction") or row.get("tipo_registro"))
    reference = str(row.get("numero_comprobante") or row.get("referencia") or row.get("reference") or row.get("id") or "")
    description = str(row.get("descripcion") or row.get("description") or row.get("glosa") or "")
    return {
        "source": source,
        "date": date_value,
        "amount": round(amount, 2),
        "direction": direction,
        "reference": reference,
        "description": description,
        "raw": row,
    }


def _tokens(text: str) -> set[str]:
    return {tok for tok in "".join(ch.lower() if ch.isalnum() else " " for ch in (text or "")).split() if len(tok) >= 3}


def reconcile_bank_rows(
    *,
    statement_rows: list[dict[str, Any]],
    system_rows: list[dict[str, Any]],
    date_window_days: int = 3,
    min_score: int = 45,
) -> dict[str, Any]:
    """Deterministic matching between a bank statement and Contifico rows.

    Exact amount is mandatory.  Direction and date proximity add confidence;
    reference token overlap breaks ties.  Ambiguous candidates are returned
    for human review instead of being silently auto-matched.
    """
    statement = [r for r in (_norm_bank_row(row, source="statement") for row in statement_rows or []) if r]
    system = [r for r in (_norm_bank_row(row, source="system") for row in system_rows or []) if r]
    used: set[int] = set()
    matches: list[dict[str, Any]] = []
    unmatched_statement: list[dict[str, Any]] = []
    for st in statement:
        st_date = datetime.strptime(st["date"], "%Y-%m-%d")
        candidates: list[tuple[int, int, dict[str, Any]]] = []
        for idx, sy in enumerate(system):
            if idx in used:
                continue
            if abs(st["amount"] - sy["amount"]) > 0.011:
                continue
            if st["direction"] and sy["direction"] and st["direction"] != sy["direction"]:
                continue
            sy_date = datetime.strptime(sy["date"], "%Y-%m-%d")
            days = abs((st_date - sy_date).days)
            if days > date_window_days:
                continue
            score = 40
            if st["direction"] and sy["direction"] and st["direction"] == sy["direction"]:
                score += 20
            score += max(0, 15 - days * 5)
            overlap = _tokens(st["reference"] + " " + st["description"]) & _tokens(sy["reference"] + " " + sy["description"])
            if overlap:
                score += min(20, len(overlap) * 8)
            candidates.append((score, idx, sy))
        candidates.sort(key=lambda item: item[0], reverse=True)
        if not candidates:
            unmatched_statement.append(st)
            continue
        best_score, best_idx, best = candidates[0]
        ambiguous = len(candidates) > 1 and (best_score - candidates[1][0]) < 10
        if ambiguous or best_score < min_score:
            unmatched_statement.append({**st, "candidates": [{"score": s, "system": sy} for s, _, sy in candidates[:3]]})
            continue
        used.add(best_idx)
        matches.append({"score": best_score, "confidence": "high" if best_score >= 70 else "medium", "statement": st, "system": best})
    unmatched_system = [sy for idx, sy in enumerate(system) if idx not in used]
    return {
        "ok": True,
        "statement_count": len(statement),
        "system_count": len(system),
        "matched_count": len(matches),
        "unmatched_statement_count": len(unmatched_statement),
        "unmatched_system_count": len(unmatched_system),
        "matches": matches,
        "unmatched_statement": unmatched_statement,
        "unmatched_system": unmatched_system,
    }


def contifico_operations_status(*, entity_id: str | None = None) -> dict[str, Any]:
    """Small read-only capability summary for agents and health checks."""
    warehouses = warehouses_list(entity_id=entity_id)
    banks = bank_accounts_list(entity_id=entity_id)
    return {
        "ok": bool(warehouses.get("ok") and banks.get("ok")),
        "entity_id": _entity_id(entity_id),
        "warehouses": warehouses,
        "bank_accounts": banks,
        "write_default": "dry_run",
        "requires_approval_for_writes": True,
    }
