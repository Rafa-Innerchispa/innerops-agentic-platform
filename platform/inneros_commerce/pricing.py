from __future__ import annotations

from decimal import Decimal

from inneros_commerce.catalog import CatalogService
from inneros_commerce.commercial_permissions import assert_order_allowed, assert_quote_allowed
from inneros_commerce.models import CartLine, OrderQuote, PricedLine, SellerEntity
from inneros_commerce.money import d, quantize_money


class PricingEngine:
    def __init__(self, catalog: CatalogService) -> None:
        self.catalog = catalog

    def quote(
        self,
        *,
        seller_entity: SellerEntity,
        tenant_id: str,
        lines: list[CartLine],
        tax_rate: Decimal | None = None,
        intent: str = "checkout",
    ) -> OrderQuote:
        if not lines:
            raise ValueError("empty_cart")
        if intent not in ("checkout", "order", "quote"):
            raise ValueError("invalid_intent")
        currency: str | None = None
        priced: list[PricedLine] = []
        for line in lines:
            if line.quantity < 1 or line.quantity > 99:
                raise ValueError("invalid_quantity")
            item = self.catalog.assert_seller_match(line.sku, seller_entity, tenant_id)
            if intent == "quote":
                assert_quote_allowed(item)
            else:
                assert_order_allowed(item)
            if intent == "checkout" and not item.allows_checkout():
                raise PermissionError("checkout_not_enabled")
            if item.inventory is not None and line.quantity > item.inventory:
                raise ValueError("insufficient_inventory")
            if currency is None:
                currency = item.currency
            elif item.currency != currency:
                raise ValueError("currency_mismatch")
            unit = quantize_money(item.unit_price, item.currency)
            total = quantize_money(unit * line.quantity, item.currency)
            priced.append(
                PricedLine(
                    sku=line.sku,
                    quantity=line.quantity,
                    unit_price=unit,
                    line_total=total,
                    title=item.title,
                    billing_kind=item.billing_kind,
                    subscription_interval=item.subscription_interval,
                )
            )
        subtotal = quantize_money(sum((p.line_total for p in priced), start=d("0")), currency or "USD")
        rate = tax_rate if tax_rate is not None else d("0")
        tax = quantize_money(subtotal * rate, currency or "USD")
        total = quantize_money(subtotal + tax, currency or "USD")
        return OrderQuote(
            seller_entity=seller_entity,
            tenant_id=tenant_id,
            currency=currency or "USD",
            lines=priced,
            subtotal=subtotal,
            tax=tax,
            total=total,
        )
