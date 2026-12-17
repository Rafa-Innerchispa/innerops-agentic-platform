"""Versioned Second Brain launch policy, public configurator and internal calculator.

The public policy file contains only commercial data. Internal costs, hours,
rates, commissions and margins live in a separate file and are only returned
through authenticated admin routes.
"""
from __future__ import annotations

import json
import os
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from inneros_commerce.commerce_auth import is_admin_request
from inneros_commerce.money import d, quantize_money

_DATA_DIR = Path(__file__).resolve().parent / "data"
_PUBLIC_PATH = _DATA_DIR / "second_brain_public_v1.json"
_INTERNAL_PATH = _DATA_DIR / "second_brain_internal_v1.json"

public_router = APIRouter(prefix="/second-brain", tags=["second-brain"])
admin_router = APIRouter(prefix="/admin/second-brain", tags=["second-brain-admin"])


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def public_policy() -> dict[str, Any]:
    policy = deepcopy(_read_json(_PUBLIC_PATH))
    rate, configured = _configured_tax_rate(policy)
    policy["tax"] = dict(policy.get("tax") or {})
    policy["tax"]["rate"] = str(rate)
    policy["tax"]["configured"] = configured
    return policy


def internal_policy() -> dict[str, Any]:
    return deepcopy(_read_json(_INTERNAL_PATH))


def _configured_tax_rate(policy: dict[str, Any]) -> tuple[Decimal, bool]:
    default = d((policy.get("tax") or {}).get("default_rate", "0.00"))
    raw = os.environ.get("INNEROS_COMMERCE_SECOND_BRAIN_TAX_RATE", "").strip()
    if not raw:
        return default, bool((policy.get("tax") or {}).get("configured_by_default", False))
    try:
        rate = d(raw)
        if Decimal("0") <= rate <= Decimal("1"):
            return rate, True
    except (InvalidOperation, ValueError):
        pass
    return default, False


def _dec(value: Any, field: str) -> Decimal:
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid_{field}") from exc


def _optional_dec(value: Any, field: str) -> Decimal | None:
    if value is None or value == "":
        return None
    return _dec(value, field)


def _tier_for_users(tiers: list[dict[str, Any]], users: int) -> dict[str, Any]:
    for tier in tiers:
        if users < int(tier["min_users"]):
            continue
        if tier.get("max_users") is None or users <= int(tier["max_users"]):
            return tier
    raise ValueError("users_out_of_range")


def _norm(value: str) -> str:
    import unicodedata

    return "".join(
        c for c in unicodedata.normalize("NFD", value.strip().lower()) if unicodedata.category(c) != "Mn"
    )


def _license_estimate(policy: dict[str, Any], plan: str, users: int) -> dict[str, Any]:
    data = (policy.get("licenses") or {}).get(plan) or {}
    min_per = d(data.get("monthly_min_per_user", "0"))
    max_per = d(data.get("monthly_max_per_user", "0"))
    return {
        "plan": plan,
        "label": data.get("label", plan),
        "label_en": data.get("label_en", data.get("label", plan)),
        "per_user_min": str(quantize_money(min_per)),
        "per_user_max": str(quantize_money(max_per)),
        "monthly_min": str(quantize_money(min_per * users)),
        "monthly_max": str(quantize_money(max_per * users)),
        "currency": policy.get("currency", "USD"),
        "included_in_setup_total": False,
        "note": data.get("note", ""),
    }


def public_quote(
    *,
    users: int,
    delivery_mode: Literal["remote", "onsite"] = "remote",
    onsite_shift: Literal["half_day", "full_day"] | None = None,
    city: str | None = None,
    extras: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    policy = public_policy()
    if not isinstance(users, int) or users < 1 or users > 100000:
        raise ValueError("invalid_users")
    if delivery_mode not in ("remote", "onsite"):
        raise ValueError("invalid_delivery_mode")
    if delivery_mode == "onsite" and onsite_shift not in ("half_day", "full_day"):
        raise ValueError("onsite_shift_required")
    if delivery_mode == "remote":
        onsite_shift = None

    tier = _tier_for_users(policy["tiers"], users)
    base = _optional_dec(tier.get("setup_price"), "setup_price")
    line_items: list[dict[str, Any]] = []
    requires_confirmation = bool(tier.get("requires_confirmation"))

    if base is not None:
        line_items.append(
            {
                "kind": "setup",
                "id": tier["id"],
                "label": tier["label"],
                "label_en": tier.get("label_en", tier["label"]),
                "amount_from": str(quantize_money(base)),
                "amount_to": str(quantize_money(base)) if tier.get("price_mode") == "fixed" else None,
                "mode": tier.get("price_mode", "fixed"),
            }
        )
    else:
        line_items.append(
            {
                "kind": "setup",
                "id": tier["id"],
                "label": tier["label"],
                "label_en": tier.get("label_en", tier["label"]),
                "amount_from": None,
                "amount_to": None,
                "mode": "quote",
            }
        )

    subtotal_from: Decimal | None = base
    subtotal_to: Decimal | None = base if tier.get("price_mode") == "fixed" else None

    if delivery_mode == "onsite" and onsite_shift:
        onsite = policy["onsite"][onsite_shift]
        onsite_from = d(onsite["from"])
        line_items.append(
            {
                "kind": "onsite",
                "id": onsite_shift,
                "label": onsite["label"],
                "label_en": onsite.get("label_en", onsite["label"]),
                "amount_from": str(quantize_money(onsite_from)),
                "amount_to": None,
                "mode": "from",
            }
        )
        requires_confirmation = True
        subtotal_from = subtotal_from + onsite_from if subtotal_from is not None else None
        subtotal_to = None
        if city:
            match = next(
                (row for row in policy["onsite"].get("travel", []) if _norm(row["city"]) == _norm(city)),
                None,
            )
            if match:
                travel_min, travel_max = d(match["min"]), d(match["max"])
                line_items.append(
                    {
                        "kind": "travel",
                        "id": match["city"],
                        "label": f"Traslado estimado · {match['city']}",
                        "label_en": f"Estimated travel · {match['city']}",
                        "amount_from": str(quantize_money(travel_min)),
                        "amount_to": str(quantize_money(travel_max)),
                        "mode": "estimate",
                    }
                )
                if subtotal_from is not None:
                    subtotal_from += travel_min
            else:
                line_items.append(
                    {
                        "kind": "travel",
                        "id": "outside",
                        "label": policy["onsite"].get("outside_city_note", "Traslado por confirmar"),
                        "label_en": policy["onsite"].get("outside_city_note_en", "Travel to be confirmed"),
                        "amount_from": None,
                        "amount_to": None,
                        "mode": "quote",
                    }
                )

    extras_by_id = {item["id"]: item for item in policy.get("extras", [])}
    selected_extras: list[dict[str, Any]] = []
    for raw in extras or []:
        if not isinstance(raw, dict):
            raise ValueError("invalid_extra")
        extra_id = str(raw.get("id", ""))
        extra = extras_by_id.get(extra_id)
        if extra is None:
            raise ValueError("unknown_extra")
        quantity = raw.get("quantity", 1)
        if not isinstance(quantity, int) or quantity < 1 or quantity > 999:
            raise ValueError("invalid_extra_quantity")
        from_unit = d(extra["from"])
        to_unit = _optional_dec(extra.get("to"), "extra_to")
        amount_from = quantize_money(from_unit * quantity)
        amount_to = quantize_money(to_unit * quantity) if to_unit is not None else None
        line_items.append(
            {
                "kind": "extra",
                "id": extra_id,
                "label": extra["label"],
                "label_en": extra.get("label_en", extra["label"]),
                "quantity": quantity,
                "unit": extra.get("unit", ""),
                "unit_en": extra.get("unit_en", extra.get("unit", "")),
                "amount_from": str(amount_from),
                "amount_to": str(amount_to) if amount_to is not None else None,
                "mode": "estimate" if amount_to is not None else "from",
                "note": extra.get("note", ""),
                "note_en": extra.get("note_en", extra.get("note", "")),
            }
        )
        selected_extras.append({"id": extra_id, "quantity": quantity})
        requires_confirmation = True
        if subtotal_from is not None:
            subtotal_from += amount_from
        if subtotal_to is not None and amount_to is not None:
            subtotal_to += amount_to
        else:
            subtotal_to = None

    rate, tax_configured = _configured_tax_rate(policy)
    tax_included = bool((policy.get("tax") or {}).get("included"))
    gross_from = subtotal_from
    gross_to = subtotal_to
    if tax_included:
        net_from = (
            quantize_money(gross_from / (Decimal("1") + rate))
            if gross_from is not None
            else None
        )
        net_to = (
            quantize_money(gross_to / (Decimal("1") + rate))
            if gross_to is not None
            else None
        )
        tax_from = (
            quantize_money(gross_from - net_from)
            if gross_from is not None and net_from is not None
            else None
        )
        tax_to = (
            quantize_money(gross_to - net_to)
            if gross_to is not None and net_to is not None
            else None
        )
        subtotal_from = net_from
        subtotal_to = net_to
        total_from = gross_from
        total_to = gross_to
    else:
        tax_from = quantize_money(subtotal_from * rate) if subtotal_from is not None else None
        tax_to = quantize_money(subtotal_to * rate) if subtotal_to is not None else None
        total_from = quantize_money(subtotal_from + tax_from) if subtotal_from is not None and tax_from is not None else None
        total_to = quantize_money(subtotal_to + tax_to) if subtotal_to is not None and tax_to is not None else None
    if subtotal_from is None:
        total_mode = "quote"
    elif requires_confirmation or subtotal_to is None or subtotal_to != subtotal_from:
        total_mode = "from"
    else:
        total_mode = "fixed"

    return {
        "ok": True,
        "policy_version": policy["policy_version"],
        "approved_at": policy.get("approved_at"),
        "currency": policy.get("currency", "USD"),
        "billing": policy.get("billing", "one_time"),
        "billing_label": policy.get("billing_label"),
        "billing_label_en": policy.get("billing_label_en"),
        "users": users,
        "delivery_mode": delivery_mode,
        "onsite_shift": onsite_shift,
        "city": city,
        "tier": {
            "id": tier["id"],
            "label": tier["label"],
            "label_en": tier.get("label_en", tier["label"]),
            "plan": tier["plan"],
            "min_users": tier["min_users"],
            "max_users": tier.get("max_users"),
            "sku": tier.get("sku"),
            "price_mode": tier.get("price_mode", "fixed"),
            "requires_confirmation": bool(tier.get("requires_confirmation")),
        },
        "line_items": line_items,
        "subtotal": str(subtotal_from) if subtotal_from is not None and subtotal_to == subtotal_from else None,
        "subtotal_from": str(subtotal_from) if subtotal_from is not None else None,
        "subtotal_to": str(subtotal_to) if subtotal_to is not None else None,
        "tax_rate": str(rate),
        "tax_rate_percent": str(quantize_money(rate * Decimal("100"))),
        "tax_configured": tax_configured,
        "tax_included": tax_included,
        "tax": str(tax_from) if tax_from is not None and tax_to == tax_from else None,
        "tax_from": str(tax_from) if tax_from is not None else None,
        "tax_to": str(tax_to) if tax_to is not None else None,
        "total": str(total_from) if total_from is not None and total_to == total_from else None,
        "total_from": str(total_from) if total_from is not None else None,
        "total_to": str(total_to) if total_to is not None else None,
        "total_mode": total_mode,
        "requires_confirmation": requires_confirmation,
        "includes": tier.get("includes", []),
        "includes_en": tier.get("includes_en", []),
        "excludes": tier.get("excludes", []),
        "excludes_en": tier.get("excludes_en", []),
        "licenses_estimate": _license_estimate(policy, tier["plan"], users),
        "conditions": policy.get("conditions", []),
        "conditions_en": policy.get("conditions_en", []),
        "selected_extras": selected_extras,
        "tax_note": (policy.get("tax") or {}).get("note", ""),
        "tax_note_en": (policy.get("tax") or {}).get("note_en", ""),
        "onsite_note": policy.get("onsite", {}).get("note", ""),
        "onsite_note_en": policy.get("onsite", {}).get("note_en", ""),
    }


def internal_calculator(
    *,
    users: int,
    price: Any = None,
    hours: Any = None,
    labor_rate_per_hour: Any = None,
    overhead_per_project: Any = None,
    extras_cost: Any = None,
    commission_rate: Any = None,
    payment_fee_rate: Any = None,
    payment_fee_fixed: Any = None,
    target_margin: Any = None,
    onsite_shift: Literal["half_day", "full_day"] | None = None,
    onsite_cost: Any = None,
    travel_cost: Any = None,
) -> dict[str, Any]:
    policy = internal_policy()
    if not isinstance(users, int) or users < 1 or users > 100000:
        raise ValueError("invalid_users")
    tier = _tier_for_users(policy["tiers"], users)
    defaults = policy.get("defaults", {})
    price_val = _optional_dec(price, "price")
    if price_val is None:
        price_val = _optional_dec(tier.get("launch_price"), "launch_price")
    if price_val is None:
        raise ValueError("price_required_for_custom_tier")
    hours_val = _optional_dec(hours, "hours")
    if hours_val is None:
        hours_val = _optional_dec(tier.get("hours"), "hours")
    if hours_val is None:
        raise ValueError("hours_required_for_custom_tier")
    labor_val = _optional_dec(labor_rate_per_hour, "labor_rate_per_hour")
    if labor_val is None:
        labor_val = d(defaults.get("labor_rate_per_hour", "16.00"))
    extras_val = _optional_dec(extras_cost, "extras_cost")
    if extras_val is None:
        extras_val = d(tier.get("extras_cost") or "0.00")
    overhead_val = _optional_dec(overhead_per_project, "overhead_per_project")
    if overhead_val is None:
        overhead_val = d(defaults.get("overhead_per_project", "0.00"))
    commission_val = _optional_dec(commission_rate, "commission_rate")
    if commission_val is None:
        commission_val = d(defaults.get("commission_rate", "0.00"))
    fee_rate_val = _optional_dec(payment_fee_rate, "payment_fee_rate")
    if fee_rate_val is None:
        fee_rate_val = d(defaults.get("payment_fee_rate", "0.00"))
    fee_fixed_val = _optional_dec(payment_fee_fixed, "payment_fee_fixed")
    if fee_fixed_val is None:
        fee_fixed_val = d(defaults.get("payment_fee_fixed", "0.00"))
    target_val = _optional_dec(target_margin, "target_margin")
    if target_val is None:
        target_val = d(policy.get("target_margin", "0.30"))
    onsite_val = _optional_dec(onsite_cost, "onsite_cost")
    if onsite_val is None:
        onsite_val = d(defaults.get("onsite_cost", "0.00"))
    travel_val = _optional_dec(travel_cost, "travel_cost")
    if travel_val is None:
        travel_val = d(defaults.get("travel_cost", "0.00"))
    for name, val in (
        ("price", price_val),
        ("hours", hours_val),
        ("labor_rate_per_hour", labor_val),
        ("overhead_per_project", overhead_val),
        ("extras_cost", extras_val),
        ("commission_rate", commission_val),
        ("payment_fee_rate", fee_rate_val),
        ("payment_fee_fixed", fee_fixed_val),
        ("target_margin", target_val),
        ("onsite_cost", onsite_val),
        ("travel_cost", travel_val),
    ):
        if val < 0:
            raise ValueError(f"invalid_{name}")
    if commission_val > 1 or fee_rate_val > 1 or target_val > 1:
        raise ValueError("rate_must_be_fraction")

    direct_cost = quantize_money(
        hours_val * labor_val + extras_val + overhead_val + onsite_val + travel_val
    )
    commission = quantize_money(price_val * commission_val)
    payment_fee = quantize_money(price_val * fee_rate_val + fee_fixed_val)
    contribution = quantize_money(price_val - direct_cost - commission - payment_fee)
    margin_pct = quantize_money(contribution / price_val * Decimal("100")) if price_val > 0 else None
    denominator = Decimal("1") - target_val - commission_val - fee_rate_val
    min_price = (
        quantize_money((direct_cost + fee_fixed_val) / denominator) if denominator > 0 else None
    )
    break_even_denom = Decimal("1") - commission_val - fee_rate_val
    break_even = (
        quantize_money((direct_cost + fee_fixed_val) / break_even_denom)
        if break_even_denom > 0
        else None
    )
    if contribution < 0:
        status = "below_cost"
    elif margin_pct is not None and margin_pct < quantize_money(target_val * Decimal("100")):
        status = "below_target"
    else:
        status = "ok"
    warnings: list[str] = []
    if contribution < 0:
        warnings.append("below_direct_cost_requires_approval")
    elif status == "below_target":
        warnings.append("margin_below_target")
    if commission_val == 0:
        warnings.append("commission_not_incorporated")
    if fee_rate_val == 0 and fee_fixed_val == 0:
        warnings.append("payment_fee_not_incorporated")
    if overhead_val == 0:
        warnings.append("overhead_not_incorporated")

    return {
        "ok": True,
        "policy_version": policy["policy_version"],
        "currency": policy.get("currency", "USD"),
        "tier": {
            "id": tier["id"],
            "min_users": tier["min_users"],
            "max_users": tier.get("max_users"),
            "launch_price": tier.get("launch_price"),
            "regular_min": tier.get("regular_min"),
            "regular_max": tier.get("regular_max"),
            "special_min": tier.get("special_min"),
            "special_max": tier.get("special_max"),
            "hours_default": tier.get("hours"),
            "extras_cost_default": tier.get("extras_cost"),
            "direct_cost_default": tier.get("direct_cost_default"),
            "min_price_30": tier.get("min_price_30"),
        },
        "inputs": {
            "users": users,
            "price": str(quantize_money(price_val)),
            "hours": str(hours_val),
            "labor_rate_per_hour": str(labor_val),
            "overhead_per_project": str(overhead_val),
            "extras_cost": str(extras_val),
            "commission_rate": str(commission_val),
            "payment_fee_rate": str(fee_rate_val),
            "payment_fee_fixed": str(fee_fixed_val),
            "target_margin": str(target_val),
            "onsite_shift": onsite_shift,
            "onsite_cost": str(onsite_val),
            "travel_cost": str(travel_val),
        },
        "costs": {
            "labor": str(quantize_money(hours_val * labor_val)),
            "extras": str(quantize_money(extras_val)),
            "overhead": str(quantize_money(overhead_val)),
            "onsite": str(quantize_money(onsite_val)),
            "travel": str(quantize_money(travel_val)),
            "direct_cost": str(direct_cost),
        },
        "revenue": {
            "price": str(quantize_money(price_val)),
            "commission": str(commission),
            "payment_fee": str(payment_fee),
        },
        "profitability": {
            "gross_margin": str(quantize_money(price_val - direct_cost)),
            "contribution": str(contribution),
            "margin_pct": str(margin_pct) if margin_pct is not None else None,
            "target_margin_pct": str(quantize_money(target_val * Decimal("100"))),
            "min_price_at_target": str(min_price) if min_price is not None else None,
            "break_even_price": str(break_even) if break_even is not None else None,
            "status": status,
            "warnings": warnings,
            "is_net_profit": False,
        },
        "notes": policy.get("notes", []),
    }


def initialize(store: Any) -> None:
    with store.transaction() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS second_brain_calc_history (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              policy_version TEXT NOT NULL,
              inputs_json TEXT NOT NULL,
              result_json TEXT NOT NULL,
              reason TEXT NOT NULL,
              actor TEXT NOT NULL,
              created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )


def _require_internal(request: Request, *, mutation: bool = False) -> str:
    if is_admin_request(request):
        return "admin-token"
    from inneros_commerce.catalog_admin import _session

    _session(request, mutation=mutation)
    return "panel-session"


class ExtraIn(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    quantity: int = Field(default=1, ge=1, le=999)


class PublicQuoteIn(BaseModel):
    users: int = Field(ge=1, le=100000)
    delivery_mode: Literal["remote", "onsite"] = "remote"
    onsite_shift: Literal["half_day", "full_day"] | None = None
    city: str | None = Field(default=None, max_length=80)
    extras: list[ExtraIn] = Field(default_factory=list, max_length=20)


class CalculatorIn(BaseModel):
    users: int = Field(ge=1, le=100000)
    price: Decimal | None = Field(default=None, ge=0)
    hours: Decimal | None = Field(default=None, ge=0)
    labor_rate_per_hour: Decimal | None = Field(default=None, ge=0)
    overhead_per_project: Decimal | None = Field(default=None, ge=0)
    extras_cost: Decimal | None = Field(default=None, ge=0)
    commission_rate: Decimal | None = Field(default=None, ge=0, le=1)
    payment_fee_rate: Decimal | None = Field(default=None, ge=0, le=1)
    payment_fee_fixed: Decimal | None = Field(default=None, ge=0)
    target_margin: Decimal | None = Field(default=None, ge=0, le=1)
    onsite_shift: Literal["half_day", "full_day"] | None = None
    onsite_cost: Decimal | None = Field(default=None, ge=0)
    travel_cost: Decimal | None = Field(default=None, ge=0)


class SnapshotIn(BaseModel):
    inputs: CalculatorIn
    reason: str = Field(min_length=5, max_length=500)


@public_router.get("/policy")
def get_public_policy() -> dict[str, Any]:
    return public_policy()


@public_router.post("/quote")
def quote_second_brain(body: PublicQuoteIn) -> dict[str, Any]:
    try:
        return public_quote(
            users=body.users,
            delivery_mode=body.delivery_mode,
            onsite_shift=body.onsite_shift,
            city=body.city,
            extras=[item.model_dump() for item in body.extras],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@admin_router.get("/policy")
def get_internal_policy(request: Request) -> dict[str, Any]:
    _require_internal(request)
    internal = internal_policy()
    return {
        "policy_version": internal["policy_version"],
        "approved_at": internal.get("approved_at"),
        "approved_by": internal.get("approved_by"),
        "status": internal.get("status"),
        "internal": internal,
        "public": public_policy(),
    }


@admin_router.post("/calculator")
def calculate_second_brain(request: Request, body: CalculatorIn) -> dict[str, Any]:
    _require_internal(request)
    try:
        return internal_calculator(**body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@admin_router.post("/calculator/snapshots")
def save_calculation(request: Request, body: SnapshotIn) -> dict[str, Any]:
    actor = _require_internal(request, mutation=True)
    from inneros_commerce.api import get_service

    svc = get_service()
    initialize(svc.store)
    try:
        result = internal_calculator(**body.inputs.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    with svc.store.transaction() as conn:
        cur = conn.execute(
            """
            INSERT INTO second_brain_calc_history
              (policy_version, inputs_json, result_json, reason, actor)
            VALUES (?,?,?,?,?)
            """,
            (
                result["policy_version"],
                json.dumps(body.inputs.model_dump(mode="json"), ensure_ascii=False),
                json.dumps(result, ensure_ascii=False),
                body.reason,
                actor,
            ),
        )
    return {"ok": True, "snapshot_id": cur.lastrowid, "calculation": result}


@admin_router.get("/calculator/history")
def calculation_history(request: Request, limit: int = 50) -> dict[str, Any]:
    _require_internal(request)
    from inneros_commerce.api import get_service

    svc = get_service()
    initialize(svc.store)
    with svc.store._lock:
        rows = svc.store._conn.execute(
            """
            SELECT id, policy_version, inputs_json, result_json, reason, actor, created_at
            FROM second_brain_calc_history
            ORDER BY id DESC LIMIT ?
            """,
            (max(1, min(limit, 200)),),
        ).fetchall()
    return {"items": [dict(row) for row in rows]}
