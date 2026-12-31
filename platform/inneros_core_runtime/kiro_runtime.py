"""Kiro as an optional InnerOS executor. Promo credits expire; never auto-renew."""

from __future__ import annotations

import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROVIDER = "kiro"
DEFAULT_DAILY = 2
DEFAULT_MONTHLY = 6


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def kiro_cli_path() -> str:
    found = shutil.which("kiro-cli")
    if found and Path(found).is_file():
        return found
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
    for cand in (
        local_app / "Kiro-Cli" / "kiro-cli.exe",
        local_app / "Programs" / "Kiro" / "bin" / "kiro.cmd",
        home / ".local" / "bin" / "kiro-cli",
    ):
        if cand.is_file():
            return str(cand)
    return ""


_STAMP_FILE = Path.home() / ".inneros" / "kiro_promo_expires_at"


def promo_expires_at() -> datetime:
    raw = os.getenv("INNEROS_KIRO_PROMO_EXPIRES_AT", "").strip()
    if raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            pass
    if not os.getenv("PYTEST_CURRENT_TEST") and _STAMP_FILE.is_file():
        try:
            return datetime.fromisoformat(_STAMP_FILE.read_text(encoding="utf-8").strip().replace("Z", "+00:00"))
        except ValueError:
            pass
    hours = int(os.getenv("INNEROS_KIRO_PROMO_HOURS", "48") or "48")
    expires = _utc_now() + timedelta(hours=max(1, min(hours, 72)))
    if not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            _STAMP_FILE.parent.mkdir(parents=True, exist_ok=True)
            _STAMP_FILE.write_text(expires.isoformat(), encoding="utf-8")
        except OSError:
            pass
    return expires


def kiro_provider_enabled(*, now: datetime | None = None) -> dict[str, Any]:
    clock = now or _utc_now()
    expires = promo_expires_at()
    cli = kiro_cli_path()
    if clock >= expires:
        return {
            "ok": False,
            "enabled": False,
            "error": "kiro_promo_expired",
            "expires_at": expires.isoformat(),
            "cli": cli,
        }
    if os.getenv("INNEROS_KIRO_DISABLED", "").strip().lower() in {"1", "true", "yes", "on"}:
        return {"ok": False, "enabled": False, "error": "kiro_disabled_by_env", "expires_at": expires.isoformat()}
    return {
        "ok": True,
        "enabled": True,
        "expires_at": expires.isoformat(),
        "cli": cli,
        "daily_hard_limit": DEFAULT_DAILY,
        "monthly_hard_limit": DEFAULT_MONTHLY,
        "hours_remaining": round((expires - clock).total_seconds() / 3600, 2),
    }
