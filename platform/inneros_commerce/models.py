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


@dataclass(frozen=True)
class CatalogItem:
    sku: str
    seller_entity: SellerEntity
    title: str
    unit_price: Decimal
    currency: str
    inventory: int | None
    subscription_interval: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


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