"""Owner Vault Stripe broker: restricted test key naming + sandbox-only fallback."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))


def _load_credentials_module():
    """Import credentials.py directly without executing the package __init__.

    The package __init__ eagerly imports CommerceService -> stripe, so on hosts
    that only run the broker unit tests (no stripe wheel) a normal import fails.
    Loading the module by path keeps the test focused and hermetic.
    """
    path = PLATFORM_ROOT / "inneros_commerce" / "credentials.py"
    spec = importlib.util.spec_from_file_location("_inneros_commerce_credentials_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_creds = _load_credentials_module()
EnvCredentialBroker = _creds.EnvCredentialBroker
OwnerVaultCredentialBroker = _creds.OwnerVaultCredentialBroker


def _fake_vault(monkeypatch, store: dict[str, str]) -> None:
    fake = types.ModuleType("inneros_core_runtime.owner_vault")

    def get_owner_credential(key: str, category: str = "", reveal: bool = False):
        assert category == "stripe"
        assert reveal is True
        if key in store:
            return {"ok": True, "key": key, "secret": store[key]}
        return {"ok": False, "error": "not_found"}

    fake.get_owner_credential = get_owner_credential  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "inneros_core_runtime.owner_vault", fake)
    import inneros_core_runtime

    monkeypatch.setattr(inneros_core_runtime, "owner_vault", fake, raising=False)


def test_restricted_test_key_without_webhook_secret(monkeypatch) -> None:
    _fake_vault(monkeypatch, {"nexus_commerce_test_secret_key": "rk_test_restricted_123"})
    broker = OwnerVaultCredentialBroker(EnvCredentialBroker())
    creds = broker.stripe_credentials("test")
    assert creds is not None
    assert creds.secret_key == "rk_test_restricted_123"
    assert creds.webhook_secret == ""
    assert creds.environment == "test"


def test_prefers_canonical_test_key_over_nexus_key(monkeypatch) -> None:
    _fake_vault(
        monkeypatch,
        {
            "test_secret_key": "sk_test_canonical",
            "nexus_commerce_test_secret_key": "rk_test_restricted_123",
            "test_webhook_secret": "whsec_canonical",
        },
    )
    creds = OwnerVaultCredentialBroker(EnvCredentialBroker()).stripe_credentials("test")
    assert creds is not None
    assert creds.secret_key == "sk_test_canonical"
    assert creds.webhook_secret == "whsec_canonical"


def test_live_requires_webhook_secret(monkeypatch) -> None:
    _fake_vault(monkeypatch, {"live_secret_key": "sk_live_only"})
    broker = OwnerVaultCredentialBroker(EnvCredentialBroker())
    assert broker.stripe_credentials("live") is None


def test_env_fallback_when_vault_empty(monkeypatch) -> None:
    _fake_vault(monkeypatch, {})
    monkeypatch.setenv("STRIPE_TEST_SECRET_KEY", "sk_test_env")
    monkeypatch.setenv("STRIPE_TEST_WEBHOOK_SECRET", "whsec_env")
    creds = OwnerVaultCredentialBroker(EnvCredentialBroker()).stripe_credentials("test")
    assert creds is not None
    assert creds.secret_key == "sk_test_env"
    assert creds.webhook_secret == "whsec_env"
