"""Resolve Cursor User API key for SDK / Cloud Agents (never log secret values)."""

from __future__ import annotations

import os
from typing import Any

VAULT_CATEGORY = "cursor"
VAULT_KEY = "api_key"


def resolve_cursor_api_key() -> dict[str, Any]:
    """Return {ok, present, source, key} — key only when present (for internal use)."""
    env = (os.getenv("CURSOR_API_KEY") or "").strip()
    if env:
        return {"ok": True, "present": True, "source": "env:CURSOR_API_KEY", "key": env}

    file_path = (os.getenv("CURSOR_API_KEY_FILE") or "").strip()
    if file_path:
        try:
            from pathlib import Path

            raw = Path(file_path).expanduser().read_text(encoding="utf-8").strip()
            if raw:
                return {"ok": True, "present": True, "source": f"file:{file_path}", "key": raw}
        except OSError:
            pass

    try:
        from inneros_core_runtime import owner_vault

        row = owner_vault.get_owner_credential(VAULT_KEY, category=VAULT_CATEGORY, reveal=True)
        secret = str((row.get("secret") or row.get("value") or "")).strip()
        if row.get("ok") and secret:
            return {"ok": True, "present": True, "source": f"owner_vault:{VAULT_CATEGORY}/{VAULT_KEY}", "key": secret}
    except Exception as exc:
        return {"ok": False, "present": False, "source": "none", "error": str(exc)[:200]}

    return {
        "ok": True,
        "present": False,
        "source": "none",
        "hint": "Mint Grok Build API key (not Grok API) at https://grok.com/dashboard → API Keys; store via scripts/inneros_store_cursor_api_key.py",
    }


def cursor_api_key_status() -> dict[str, Any]:
    row = resolve_cursor_api_key()
    return {
        "ok": True,
        "present": bool(row.get("present")),
        "source": row.get("source"),
        "hint": row.get("hint"),
    }


def probe_cursor_api_key_auth(*, timeout: float = 8.0) -> dict[str, Any]:
    """Read-only network probe: present vs actually authenticated (no secret logging)."""
    import base64
    import json
    import urllib.error
    import urllib.request

    cred = resolve_cursor_api_key()
    if not cred.get("present"):
        return {
            "ok": True,
            "present": False,
            "authenticated": False,
            "error": "cursor_api_key_missing",
            "source": cred.get("source"),
        }
    api_key = str(cred.get("key") or "")
    base = (os.getenv("CURSOR_CLOUD_API_BASE") or "https://api.cursor.com").rstrip("/")
    token = base64.b64encode(f"{api_key}:".encode()).decode()
    req = urllib.request.Request(
        f"{base}/v0/me",
        headers={"Authorization": f"Basic {token}", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(4096).decode("utf-8", errors="replace")
            parsed = json.loads(body) if body.strip().startswith("{") else {}
            return {
                "ok": True,
                "present": True,
                "authenticated": resp.status < 400,
                "source": cred.get("source"),
                "status_code": resp.status,
                "user_id": str(parsed.get("id") or parsed.get("userId") or "")[:64] or None,
            }
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read(512).decode("utf-8", errors="replace").lower()
        except Exception:
            pass
        invalid = exc.code in {401, 403} or "invalid" in detail and "api" in detail
        return {
            "ok": True,
            "present": True,
            "authenticated": False,
            "source": cred.get("source"),
            "status_code": exc.code,
            "error": "cursor_api_key_invalid" if invalid else f"http_{exc.code}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "present": True,
            "authenticated": False,
            "source": cred.get("source"),
            "error": str(exc)[:120],
        }
