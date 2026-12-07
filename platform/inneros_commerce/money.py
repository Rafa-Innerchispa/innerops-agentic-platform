from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any


def d(value: str | int | float | Decimal) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def quantize_money(amount: Decimal, currency: str = "USD") -> Decimal:
    exp = Decimal("0.01") if currency.upper() != "JPY" else Decimal("1")
    return amount.quantize(exp, rounding=ROUND_HALF_UP)


def minor_units(amount: Decimal, currency: str = "USD") -> int:
    q = quantize_money(amount, currency)
    if currency.upper() == "JPY":
        return int(q)
    return int(q * 100)


def from_minor_units(cents: int, currency: str = "USD") -> Decimal:
    if currency.upper() == "JPY":
        return d(cents)
    return quantize_money(d(cents) / 100, currency)


def money_dict(amount: Decimal, currency: str) -> dict[str, Any]:
    return {"amount": str(quantize_money(amount, currency)), "currency": currency.upper()}