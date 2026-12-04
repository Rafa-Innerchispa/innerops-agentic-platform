from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from inneros_commerce.money import d, quantize_money


@dataclass(frozen=True)
class FeeSchedule:
    version: str
    provider: str
    percent: Decimal
    fixed: Decimal
    declined_attempt_fee: Decimal | None = None
    radar_per_tx: Decimal | None = None
    fx_markup_percent: Decimal | None = None
    tax_on_fee_percent: Decimal | None = None
    unknown: bool = False


@dataclass
class FinanceBreakdown:
    gross: Decimal
    currency: str
    payment_fees: Decimal
    declined_fees: Decimal
    direct_cost: Decimal
    sales_commission: Decimal
    gross_margin: Decimal
    contribution_margin: Decimal
    indirect_tax_collected: Decimal
    prudent_reserve: Decimal
    net_liquid: Decimal
    can_execute_transfer: bool
    warnings: list[str]
    schedule_version: str


class FinanceEngine:
    """Dinero / CommerceOps deterministic calculator — SIMULATION_ONLY for transfers."""

    def __init__(self, reserve_rate: Decimal | None = None) -> None:
        self.reserve_rate = reserve_rate if reserve_rate is not None else d("0.15")

    def compute(
        self,
        *,
        gross: Decimal,
        currency: str,
        schedule: FeeSchedule,
        direct_cost: Decimal,
        sales_commission: Decimal,
        indirect_tax: Decimal | None = None,
        declined_attempts: int = 0,
        include_radar: bool = True,
    ) -> FinanceBreakdown:
        warnings: list[str] = []
        if schedule.unknown:
            warnings.append("fee_schedule_unknown_blocking_quote")

        gross_q = quantize_money(gross, currency)
        pct_fee = quantize_money(gross_q * schedule.percent, currency)
        fixed_fee = quantize_money(schedule.fixed, currency)
        payment_fees = quantize_money(pct_fee + fixed_fee, currency)
        if include_radar and schedule.radar_per_tx is not None:
            payment_fees = quantize_money(payment_fees + schedule.radar_per_tx, currency)
        if schedule.fx_markup_percent:
            payment_fees = quantize_money(
                payment_fees + quantize_money(gross_q * schedule.fx_markup_percent, currency), currency
            )

        declined_fees = d("0")
        if schedule.declined_attempt_fee is not None and declined_attempts:
            declined_fees = quantize_money(schedule.declined_attempt_fee * declined_attempts, currency)

        if schedule.tax_on_fee_percent:
            payment_fees = quantize_money(
                payment_fees + quantize_money(payment_fees * schedule.tax_on_fee_percent, currency),
                currency,
            )

        tax_collected = quantize_money(indirect_tax or d("0"), currency)
        gross_margin = quantize_money(gross_q - direct_cost, currency)
        contribution = quantize_money(
            gross_margin - payment_fees - declined_fees - sales_commission, currency
        )
        reserve = d("0")
        if contribution > 0:
            reserve = quantize_money(contribution * self.reserve_rate, currency)
        net_liquid = quantize_money(contribution - reserve, currency)

        return FinanceBreakdown(
            gross=gross_q,
            currency=currency,
            payment_fees=payment_fees,
            declined_fees=declined_fees,
            direct_cost=quantize_money(direct_cost, currency),
            sales_commission=quantize_money(sales_commission, currency),
            gross_margin=gross_margin,
            contribution_margin=contribution,
            indirect_tax_collected=tax_collected,
            prudent_reserve=reserve,
            net_liquid=net_liquid,
            can_execute_transfer=False,
            warnings=warnings,
            schedule_version=schedule.version,
        )

    def compare_providers(
        self, gross: Decimal, currency: str, schedules: list[FeeSchedule], **kwargs: Any
    ) -> list[dict[str, Any]]:
        rows = []
        for sch in schedules:
            bd = self.compute(gross=gross, currency=currency, schedule=sch, **kwargs)
            rows.append(
                {
                    "provider": sch.provider,
                    "net_liquid": str(bd.net_liquid),
                    "payment_fees": str(bd.payment_fees),
                    "blocked": sch.unknown,
                    "warnings": bd.warnings,
                }
            )
        return sorted(rows, key=lambda r: Decimal(r["net_liquid"]), reverse=True)


STRIPE_US_CARD_DOMESTIC = FeeSchedule(
    version="stripe-us-dom-2026-12-04",
    provider="stripe",
    percent=d("0.029"),
    fixed=d("0.30"),
    declined_attempt_fee=None,
    radar_per_tx=d("0.05"),
)

DATAFAST_UNKNOWN = FeeSchedule(
    version="datafast-pending-contract",
    provider="datafast",
    percent=d("0"),
    fixed=d("0"),
    unknown=True,
)