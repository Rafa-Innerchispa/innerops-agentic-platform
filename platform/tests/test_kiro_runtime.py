from __future__ import annotations

from datetime import datetime, timedelta, timezone

from inneros_core_runtime.kiro_runtime import kiro_provider_enabled


def test_kiro_disabled_by_env(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_KIRO_DISABLED", "1")
    monkeypatch.setenv("INNEROS_KIRO_PROMO_EXPIRES_AT", "2099-01-01T00:00:00+00:00")
    out = kiro_provider_enabled()
    assert out["enabled"] is False
    assert out["error"] == "kiro_disabled_by_env"


def test_kiro_promo_expired(monkeypatch) -> None:
    monkeypatch.delenv("INNEROS_KIRO_DISABLED", raising=False)
    monkeypatch.setenv("INNEROS_KIRO_PROMO_EXPIRES_AT", "2020-01-01T00:00:00+00:00")
    out = kiro_provider_enabled(now=datetime.now(timezone.utc))
    assert out["enabled"] is False
    assert out["error"] == "kiro_promo_expired"


def test_kiro_enabled_within_window(monkeypatch) -> None:
    monkeypatch.delenv("INNEROS_KIRO_DISABLED", raising=False)
    future = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()
    monkeypatch.setenv("INNEROS_KIRO_PROMO_EXPIRES_AT", future)
    out = kiro_provider_enabled()
    assert out["enabled"] is True
    assert out["daily_hard_limit"] == 2
    assert out["monthly_hard_limit"] == 6
