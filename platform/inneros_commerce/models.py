from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any


class SellerEntity(StrEnum):
    INNERCHISPA_LLC = "ent_innerchispa"
    PCDOCTOR_SA = "ent_pcdoctor"


class PaymentProvider(StrEnum):
    STRIPE = "stripe"
    DATAFAST = "datafast"
    PAYPHONE = "payphone"


class OrderStatus(StrEnum):
    DRAFT = "draft"
    PENDING_PAYMENT = "pending_payment"
    PAID = "paid"
    FULFILLED = "fulfilled"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"
    DISPUTED = "disputed"


class PaymentStatus(StrEnum):
    CREATED = "created"
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REQUIRES_REVIEW = "requires_review"
    REFUNDED = "refunded"
    DISPUTED = "disputed"


class GuardianDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    REVIEW_REQUIRED = "review_required"


class CommercialStatus(StrEnum):
    APPROVED = "approved"
    PILOT = "pilot"
    PROPOSAL = "proposal"
    QUOTE_ONLY = "quote_only"
    INTERNAL = "internal"


@dataclass(frozen=True)
class CatalogItem:
    sku: str
    seller_entity: SellerEntity
    title: str
    unit_price: Decimal
    currency: str
    inventory: int | None
    subscription_interval: str | None = None
    commercial_status: CommercialStatus = CommercialStatus.PROPOSAL
    checkout_enabled: bool = False
    price_tbd: bool = False
    billing_kind: str = "one_time"
    family: str | None = None
    related_sku: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def allows_checkout(self) -> bool:
        if self.price_tbd or self.unit_price <= 0:
            return False
        if self.commercial_status == CommercialStatus.QUOTE_ONLY:
            return False
        if self.commercial_status == CommercialStatus.INTERNAL:
            return self.checkout_enabled
        return self.checkout_enabled

    def allows_quote_request(self) -> bool:
        if self.commercial_status == CommercialStatus.INTERNAL:
            return False
        if self.metadata.get("publicar_web") is False:
            return False
        return self.commercial_status in (
            CommercialStatus.QUOTE_ONLY,
            CommercialStatus.PROPOSAL,
            CommercialStatus.PILOT,
            CommercialStatus.APPROVED,
        )

    def allows_pending_order(self) -> bool:
        """Contract / order without immediate hosted checkout."""
        if self.price_tbd or self.unit_price <= 0:
            return False
        if self.commercial_status in (CommercialStatus.QUOTE_ONLY, CommercialStatus.INTERNAL):
            return False
        return True


@dataclass
class CartLine:
    sku: str
    quantity: int


@dataclass
class PricedLine:
    sku: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    title: str


@dataclass
class OrderQuote:
    seller_entity: SellerEntity
    tenant_id: str
    currency: str
    lines: list[PricedLine]
    subtotal: Decimal
    tax: Decimal
    total: Decimal


@dataclass
class GuardianVerdict:
    decision: GuardianDecision
    risk_score: int
    reasons: list[str]
    signals: dict[str, Any] = field(default_factory=dict)