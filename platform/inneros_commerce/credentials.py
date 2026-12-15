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


def _vault_secret(owner_vault, key: str) -> str:
    try:
        row = owner_vault.get_owner_credential(key, category="stripe", reveal=True)
    except Exception:
        return ""
    if not isinstance(row, dict):
        return ""
    return str(row.get("secret") or "").strip()


class OwnerVaultCredentialBroker:
    """Reads Stripe keys from Owner Vault (category stripe) with env fallback.

    Key names supported per environment (first non-empty wins):
      test: test_secret_key, nexus_commerce_test_secret_key
      live: live_secret_key
    Webhook secrets:
      test: test_webhook_secret, nexus_commerce_test_webhook_secret
      live: live_webhook_secret

    Sandbox (`test`) may run checkout with only the restricted secret key while
    the endpoint signing secret is still pending; the webhook route fails closed
    (`invalid_webhook`) because `verify_webhook` rejects an empty secret.
    Live mode keeps requiring both keys so no real charge can be taken without
    a way to confirm it.
    """

    def __init__(self, fallback: CredentialBroker | None = None) -> None:
        self._fallback = fallback or EnvCredentialBroker()

    def _candidate_keys(self, env: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        override = os.environ.get("INNEROS_STRIPE_TEST_KEY_REF", "").strip() if env == "test" else ""
        if env == "test":
            secret_keys = tuple(k for k in (override, "test_secret_key", "nexus_commerce_test_secret_key") if k)
            webhook_keys = (
                "test_webhook_secret",
                "nexus_commerce_test_webhook_secret",
            )
        else:
            secret_keys = ("live_secret_key",)
            webhook_keys = ("live_webhook_secret",)
        return secret_keys, webhook_keys

    def stripe_credentials(self, environment: str) -> StripeCredentials | None:
        env = environment.lower()
        if env not in ("test", "live"):
            return None
        try:
            from inneros_core_runtime import owner_vault

            secret_keys, webhook_keys = self._candidate_keys(env)
            sk = ""
            for key in secret_keys:
                sk = _vault_secret(owner_vault, key)
                if sk:
                    break
            wh = ""
            for key in webhook_keys:
                wh = _vault_secret(owner_vault, key)
                if wh:
                    break
            if sk and (wh or env == "test"):
                return StripeCredentials(secret_key=sk, webhook_secret=wh, environment=env)
        except Exception:
            pass
        return self._fallback.stripe_credentials(environment)
