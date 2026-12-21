from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pytest

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_commerce.finance_engine import (
    DATAFAST_UNKNOWN,
    FeeSchedule,
    FinanceEngine,
    STRIPE_US_CARD_DOMESTIC,
)
from inneros_commerce.money import d


@pytest.fixture
def eng() -> FinanceEngine:
    return FinanceEngine(reserve_rate=d("0.15"))


def test_gross_margin_subtracts_direct_cost(eng: FinanceEngine) -> None:
    bd = eng.compute(
        gross=d("100"),
        currency="USD",
        schedule=STRIPE_US_CARD_DOMESTIC,
        direct_cost=d("40"),
        sales_commission=d("0"),
    )
    assert bd.gross_margin == Decimal("60.00")


def test_contribution_less_than_gross_after_fees(eng: FinanceEngine) -> None:
    bd = eng.compute(
        gross=d("100"),
        currency="USD",
        schedule=STRIPE_US_CARD_DOMESTIC,
        direct_cost=d("20"),
        sales_commission=d("5"),
    )
    assert bd.contribution_margin < bd.gross_margin


def test_prudent_reserve_positive_contribution(eng: FinanceEngine) -> None:
    bd = eng.compute(
        gross=d("200"),
        currency="USD",
        schedule=STRIPE_US_CARD_DOMESTIC,
        direct_cost=d("50"),
        sales_commission=d("0"),
    )
    assert bd.prudent_reserve > 0
    assert bd.net_liquid < bd.contribution_margin


def test_negative_margin_allowed(eng: FinanceEngine) -> None:
    bd = eng.compute(
        gross=d("10"),
        currency="USD",
        schedule=STRIPE_US_CARD_DOMESTIC,
        direct_cost=d("50"),
        sales_commission=d("0"),
    )
    assert bd.contribution_margin < 0


def test_declined_attempt_fees(eng: FinanceEngine) -> None:
    sch = FeeSchedule(
        version="t",
        provider="x",
        percent=d("0.03"),
        fixed=d("0.30"),
        declined_attempt_fee=d("0.20"),
    )
    bd = eng.compute(
        gross=d("100"),
        currency="USD",
        schedule=sch,
        direct_cost=d("0"),
        sales_commission=d("0"),
        declined_attempts=3,
    )
    assert bd.declined_fees == Decimal("0.60")


def test_unknown_provider_warns(eng: FinanceEngine) -> None:
    bd = eng.compute(
        gross=d("100"),
        currency="USD",
        schedule=DATAFAST_UNKNOWN,
        direct_cost=d("0"),
        sales_commission=d("0"),
    )
    assert "fee_schedule_unknown_blocking_quote" in bd.warnings


def test_compare_providers_orders_by_net(eng: FinanceEngine) -> None:
    low = FeeSchedule(version="a", provider="cheap", percent=d("0.01"), fixed=d("0"))
    high = FeeSchedule(version="b", provider="costly", percent=d("0.10"), fixed=d("5"))
    ranked = eng.compare_providers(
        d("500"), "USD", [high, low], direct_cost=d("100"), sales_commission=d("0")
    )
    assert ranked[0]["provider"] == "cheap"


@pytest.mark.parametrize(
    "gross,fixed,percent",
    [
        ("590", "0.30", "0.029"),
        ("49", "0.30", "0.029"),
        ("9.99", "0.30", "0.029"),
    ],
)
def test_small_ticket_stripe_fee(eng: FinanceEngine, gross: str, fixed: str, percent: str) -> None:
    sch = FeeSchedule(
        version="stripe-small",
        provider="stripe",
        percent=d(percent),
        fixed=d(fixed),
        radar_per_tx=d("0.05"),
    )
    bd = eng.compute(
        gross=d(gross),
        currency="USD",
        schedule=sch,
        direct_cost=d("0"),
        sales_commission=d("0"),
    )
    assert bd.payment_fees > 0


def test_tax_on_fee_optional(eng: FinanceEngine) -> None:
    sch = FeeSchedule(
        version="iva-fee",
        provider="payphone",
        percent=d("0.05"),
        fixed=d("0"),
        tax_on_fee_percent=d("0.15"),
    )
    bd = eng.compute(
        gross=d("100"),
        currency="USD",
        schedule=sch,
        direct_cost=d("0"),
        sales_commission=d("0"),
    )
    assert bd.payment_fees > d("5")


def test_never_execute_transfer(eng: FinanceEngine) -> None:
    bd = eng.compute(
        gross=d("1000"),
        currency="USD",
        schedule=STRIPE_US_CARD_DOMESTIC,
        direct_cost=d("100"),
        sales_commission=d("0"),
    )
    assert bd.can_execute_transfer is False