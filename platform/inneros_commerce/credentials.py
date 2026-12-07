from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class StripeCredentials:
    secret_key: str
    webhook_secret: str
    environment: str  # test | live


class CredentialBroker(Protocol):
    def stripe_credentials(self, environment: str) -> StripeCredentials | None: ...


class EnvCredentialBroker:
    """Sandbox-first: reads STRIPE_TEST_* / STRIPE_LIVE_* without logging secrets."""

    def stripe_credentials(self, environment: str) -> StripeCredentials | None:
        env = environment.lower()
        if env not in ("test", "live"):
            return None
        prefix = "STRIPE_TEST_" if env == "test" else "STRIPE_LIVE_"
        sk = os.environ.get(f"{prefix}SECRET_KEY", "").strip()
        wh = os.environ.get(f"{prefix}WEBHOOK_SECRET", "").strip()
        if not sk or not wh:
            return None
        return StripeCredentials(secret_key=sk, webhook_secret=wh, environment=env)


class MapCredentialBroker:
    def __init__(self, mapping: dict[str, StripeCredentials]) -> None:
        self._mapping = mapping

    def stripe_credentials(self, environment: str) -> StripeCredentials | None:
        return self._mapping.get(environment.lower())


class OwnerVaultCredentialBroker:
    """Reads Stripe keys from Owner Vault (category stripe) with env fallback."""

    def __init__(self, fallback: CredentialBroker | None = None) -> None:
        self._fallback = fallback or EnvCredentialBroker()

    def stripe_credentials(self, environment: str) -> StripeCredentials | None:
        env = environment.lower()
        if env not in ("test", "live"):
            return None
        try:
            from inneros_core_runtime import owner_vault

            sk_key = f"{env}_secret_key"
            wh_key = f"{env}_webhook_secret"
            sk = owner_vault.get_owner_credential(sk_key, category="stripe", reveal=True)
            wh = owner_vault.get_owner_credential(wh_key, category="stripe", reveal=True)
            if sk and wh and sk.get("secret") and wh.get("secret"):
                return StripeCredentials(
                    secret_key=str(sk["secret"]),
                    webhook_secret=str(wh["secret"]),
                    environment=env,
                )
        except Exception:
            pass
        return self._fallback.stripe_credentials(environment)