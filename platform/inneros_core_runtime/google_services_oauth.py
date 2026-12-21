"""Official Google Workspace/YouTube OAuth services flow with encrypted Owner Vault storage and auto-refresh.

Reuses the existing Google OAuth client credentials from voice_auth without altering VoiceOps login.
"""
from __future__ import annotations

import json
import secrets
import time
from typing import Any
from urllib.parse import urlencode

DEFAULT_SERVICE_SCOPES: tuple[str, ...] = (
    "openid",
    "email",
    "profile",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/contacts.readonly",
    "https://www.googleapis.com/auth/documents.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/youtube.readonly",
)
VAULT_CATEGORY = "google_oauth_services"


def _vault_key(email: str) -> str:
    return f"{(email or 'pcdoctorgye@gmail.com').strip().lower()}_tokens"


def new_services_oauth_state(account_hint: str = "pcdoctorgye@gmail.com") -> str:
    from inneros_core_runtime import voice_auth

    payload = json.dumps(
        {
            "exp": int(time.time()) + 3600,
            "nonce": secrets.token_hex(8),
            "kind": "google_services",
            "account_hint": (account_hint or "pcdoctorgye@gmail.com").strip().lower(),
        },
        separators=(",", ":"),
    )
    return voice_auth._sign(payload)


def verify_services_oauth_state(state: str) -> dict[str, Any] | None:
    from inneros_core_runtime import voice_auth

    data = voice_auth._unsign(state or "")
    if isinstance(data, dict) and data.get("kind") == "google_services":
        return data
    return None


def build_google_services_consent_url(
    account_hint: str = "pcdoctorgye@gmail.com",
    *,
    scopes: tuple[str, ...] = DEFAULT_SERVICE_SCOPES,
) -> str:
    from inneros_core_runtime import voice_auth

    params = {
        "client_id": voice_auth._oauth_client_id(),
        "redirect_uri": voice_auth._oauth_redirect_uri(),
        "response_type": "code",
        "scope": " ".join(scopes),
        "state": new_services_oauth_state(account_hint),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "login_hint": account_hint,
    }
    return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"


def exchange_and_store_services_tokens(
    code: str,
    *,
    account_hint: str = "pcdoctorgye@gmail.com",
    http_post: Any = None,
    http_get: Any = None,
) -> dict[str, Any]:
    """Exchange authorization code for access + refresh_token and store encrypted in Owner Vault."""
    import httpx
    from inneros_core_runtime import owner_vault, voice_auth

    post_fn = http_post or httpx.post
    get_fn = http_get or httpx.get
    resp = post_fn(
        "https://oauth2.googleapis.com/token",
        data={
            "code": code,
            "client_id": voice_auth._oauth_client_id(),
            "client_secret": voice_auth._oauth_client_secret(),
            "redirect_uri": voice_auth._oauth_redirect_uri(),
            "grant_type": "authorization_code",
        },
        timeout=30.0,
    )
    if getattr(resp, "status_code", 500) >= 400:
        raise RuntimeError(f"google_token_exchange_failed:{getattr(resp, 'status_code', 500)}")
    tok = resp.json()
    access_token = str(tok.get("access_token") or "").strip()
    refresh_token = str(tok.get("refresh_token") or "").strip()
    expires_in = int(tok.get("expires_in") or 3600)
    if not access_token:
        raise RuntimeError("google_access_token_missing")

    email = account_hint.strip().lower()
    try:
        u = get_fn(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15.0,
        )
        if getattr(u, "status_code", 500) == 200:
            email = str(u.json().get("email") or email).strip().lower()
    except Exception:
        pass

    # Preserve previously stored refresh_token if Google omits it on re-consent
    if not refresh_token:
        try:
            prev = owner_vault.get_owner_credential(_vault_key(email), category=VAULT_CATEGORY, reveal=True)
            prev_raw = (prev.get("value") or prev.get("secret") or "").strip()
            if prev_raw:
                refresh_token = str(json.loads(prev_raw).get("refresh_token") or "")
        except Exception:
            pass

    bundle = {
        "email": email,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": int(time.time()) + max(60, expires_in - 60),
        "scope": str(tok.get("scope") or " ".join(DEFAULT_SERVICE_SCOPES)),
    }
    saved = owner_vault.save_owner_credential(
        key=_vault_key(email),
        secret=json.dumps(bundle),
        category=VAULT_CATEGORY,
        label=f"Google Services OAuth ({email})",
        actor="RAFAEL",
    )
    return {
        "ok": True,
        "email": email,
        "has_refresh_token": bool(refresh_token),
        "scope": bundle["scope"],
        "vault_id": saved.get("vault_id"),
    }


def get_valid_access_token(
    account_hint: str = "pcdoctorgye@gmail.com",
    *,
    http_post: Any = None,
) -> str:
    """Return a valid access_token from Owner Vault, automatically refreshing via refresh_token if expired."""
    import httpx
    from inneros_core_runtime import owner_vault, voice_auth

    email = account_hint.strip().lower()
    cred = owner_vault.get_owner_credential(_vault_key(email), category=VAULT_CATEGORY, reveal=True)
    raw = (cred.get("value") or cred.get("secret") or "").strip()
    if not raw:
        raise RuntimeError(f"missing_google_services_oauth_in_vault:{email}")
    bundle = json.loads(raw)
    if int(bundle.get("expires_at") or 0) > int(time.time()) + 30 and bundle.get("access_token"):
        return str(bundle["access_token"])

    refresh_token = str(bundle.get("refresh_token") or "").strip()
    if not refresh_token:
        raise RuntimeError(f"missing_refresh_token_in_vault:{email}")

    post_fn = http_post or httpx.post
    resp = post_fn(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": voice_auth._oauth_client_id(),
            "client_secret": voice_auth._oauth_client_secret(),
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=30.0,
    )
    if getattr(resp, "status_code", 500) >= 400:
        raise RuntimeError(f"google_token_refresh_failed:{getattr(resp, 'status_code', 500)}")
    tok = resp.json()
    new_access = str(tok.get("access_token") or "").strip()
    if not new_access:
        raise RuntimeError("google_refreshed_access_token_missing")
    bundle["access_token"] = new_access
    bundle["expires_at"] = int(time.time()) + max(60, int(tok.get("expires_in") or 3600) - 60)
    owner_vault.save_owner_credential(
        key=_vault_key(email),
        secret=json.dumps(bundle),
        category=VAULT_CATEGORY,
        label=f"Google Services OAuth ({email})",
        actor="RAFAEL",
    )
    return new_access
