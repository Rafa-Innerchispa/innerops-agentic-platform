from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from inneros_commerce.models import GuardianDecision, GuardianVerdict, OrderQuote
from inneros_commerce.store import CommerceStore

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass
class GuardianConfig:
    max_checkout_attempts_per_email_hour: int = 8
    max_failed_payments_per_ip_hour: int = 12
    high_ticket_threshold_usd: Decimal = Decimal("1000")
    card_testing_max_small_attempts: int = 5
    card_testing_small_max_usd: Decimal = Decimal("5")


class PaymentGuardian:
    """Deterministic antifraud — never approves solely via LLM."""

    def __init__(self, store: CommerceStore, config: GuardianConfig | None = None) -> None:
        self.store = store
        self.config = config or GuardianConfig()

    def evaluate_checkout(
        self,
        *,
        quote: OrderQuote,
        buyer_email: str,
        client_ip: str,
        tenant_id: str,
        user_agent: str = "",
        price_tamper_detected: bool = False,
    ) -> GuardianVerdict:
        reasons: list[str] = []
        risk = 0
        signals: dict[str, Any] = {}

        if not self.store.payments_enabled():
            return self._finalize(
                "checkout",
                GuardianVerdict(GuardianDecision.DENY, 100, ["emergency_stop_active"], signals),
                tenant_id,
            )

        if quote.tenant_id != tenant_id:
            reasons.append("tenant_mismatch")
            risk += 80

        if price_tamper_detected:
            reasons.append("price_tamper")
            risk += 90

        email = buyer_email.strip().lower()
        if not _EMAIL_RE.match(email):
            reasons.append("email_invalid")
            risk += 40
        elif email.endswith("@mailinator.com") or email.endswith("@tempmail.com"):
            reasons.append("disposable_email")
            risk += 25

        ip = client_ip or "unknown"
        with self.store.transaction() as conn:
            count, ok = self.store.bump_attempt(
                conn, "checkout_email", f"{email}:{tenant_id}", self.config.max_checkout_attempts_per_email_hour
            )
            signals["email_attempts_hour"] = count
            if not ok:
                reasons.append("rate_limit_email")
                risk += 50

        if quote.total <= self.config.card_testing_small_max_usd:
            with self.store.transaction() as conn:
                c2, ok2 = self.store.bump_attempt(
                    conn,
                    "small_amount",
                    f"{email}",
                    self.config.card_testing_max_small_attempts,
                )
                signals["small_amount_attempts"] = c2
                if not ok2:
                    reasons.append("card_testing_pattern")
                    risk += 60

        if quote.total >= self.config.high_ticket_threshold_usd:
            reasons.append("high_ticket_review")
            risk += 30

        if "bot" in user_agent.lower() or user_agent == "":
            reasons.append("suspicious_client")
            risk += 15

        decision = GuardianDecision.ALLOW
        if risk >= 70 or "tenant_mismatch" in reasons or "price_tamper" in reasons:
            decision = GuardianDecision.DENY
        elif risk >= 35 or "high_ticket_review" in reasons:
            decision = GuardianDecision.REVIEW_REQUIRED

        verdict = GuardianVerdict(decision=decision, risk_score=min(risk, 100), reasons=reasons or ["ok"], signals=signals)
        return self._finalize("checkout", verdict, tenant_id)

    def record_failed_payment(self, buyer_email: str, client_ip: str) -> None:
        ip = client_ip or "unknown"
        with self.store.transaction() as conn:
            self.store.bump_attempt(
                conn, "failed_payment_ip", ip, self.config.max_failed_payments_per_ip_hour
            )
            self.store.bump_attempt(conn, "failed_payment_email", buyer_email.lower(), 20)

    def _finalize(self, scope: str, verdict: GuardianVerdict, tenant_id: str) -> GuardianVerdict:
        self.store.audit_guardian(
            scope,
            verdict.decision.value,
            verdict.risk_score,
            verdict.reasons,
            {"tenant_id": tenant_id, **verdict.signals},
        )
        return verdict