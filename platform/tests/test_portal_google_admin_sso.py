"""Regression tests for the InnerOS portal Google-admin SSO handoff.

These tests exercise the security boundaries without contacting Google or Mongo:
  * only the two owner Google identities may receive admin access;
  * OAuth state and handoff codes are allowlisted, short-lived and one-use;
  * the portal rejects hostile Host/Origin values and public registration.
"""
from __future__ import annotations

import hashlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
PORTAL_DIR = ROOT / "services" / "swarm_os"
if str(PORTAL_DIR) not in sys.path:
    sys.path.insert(0, str(PORTAL_DIR))

from inneros_core_runtime import voice_auth  # noqa: E402
from inneros_core_runtime import voice_gateway  # noqa: E402
import portal_server  # noqa: E402


OWNER_EMAILS = {"rlopez@innerchispa.us", "rafagye@gmail.com"}
PORTAL_CALLBACK = "https://inneros.innerchispa.us/api/auth/google/callback"


@pytest.fixture(autouse=True)
def _clear_dependency_overrides():
    yield
    portal_server.app.dependency_overrides.clear()


def _db_mock():
    db = MagicMock()
    collection = MagicMock()
    db.__getitem__.return_value = collection
    return db, collection


def _voice_start(client: TestClient, portal_state: str) -> str:
    def _fake_authorize_url(state: str) -> str:
        return f"https://accounts.google.com/o/oauth2/v2/auth?synthetic=1&state={state}"

    with patch.object(voice_gateway.voice_auth, "google_oauth_configured", return_value=True), patch.object(
        voice_gateway.voice_auth,
        "google_authorize_url",
        side_effect=_fake_authorize_url,
    ):
        response = client.get(
            "/api/voice/auth/google",
            params={"portal_return": PORTAL_CALLBACK, "portal_state": portal_state},
            follow_redirects=False,
        )
    assert response.status_code == 302
    state = parse_qs(urlparse(response.headers["location"]).query)["state"][0]
    assert state
    return state


def test_owner_google_allowlist_is_exact():
    assert set(voice_auth.ADMIN_GOOGLE_EMAILS) == OWNER_EMAILS


def test_signing_secret_never_falls_back_to_a_known_literal():
    assert voice_auth.SESSION_SECRET != "ralfia-voice-dev-change-me"
    assert len(voice_auth.SESSION_SECRET) >= 32
    assert voice_gateway.voice_auth.SESSION_SECRET == voice_auth.SESSION_SECRET


@pytest.mark.parametrize(
    "candidate",
    [
        PORTAL_CALLBACK,
        "http://192.168.1.4:2002/api/auth/google/callback",
        "http://localhost:2002/api/auth/google/callback",
        "http://127.0.0.1:2002/api/auth/google/callback",
    ],
)
def test_portal_return_allowlist_accepts_only_known_callbacks(candidate):
    assert voice_auth.portal_return_allowed(candidate) is True


@pytest.mark.parametrize(
    "candidate",
    [
        "https://evil.example/api/auth/google/callback",
        "https://inneros.innerchispa.us.evil.example/api/auth/google/callback",
        "http://inneros.innerchispa.us/api/auth/google/callback",
        "https://inneros.innerchispa.us/api/auth/google/callback?next=https://evil.example",
        "https://inneros.innerchispa.us/api/auth/google/callback#fragment",
        "",
    ],
)
def test_portal_return_allowlist_rejects_hostile_values(candidate):
    assert voice_auth.portal_return_allowed(candidate) is False


def test_oauth_state_round_trip_carries_portal_binding():
    portal_state = "p" * 48
    state = voice_auth.new_oauth_state(portal_return=PORTAL_CALLBACK, portal_state=portal_state)
    payload = voice_auth.oauth_state_payload(state)
    assert payload is not None
    assert payload["kind"] == "google"
    assert payload["flow"] == "inneros_portal"
    assert payload["portal_return"] == PORTAL_CALLBACK
    assert payload["portal_state"] == portal_state
    assert voice_auth.verify_oauth_state(state) is True


def test_oauth_state_rejects_incomplete_or_unsafe_portal_binding():
    with pytest.raises(ValueError, match="portal_oauth_state_incomplete"):
        voice_auth.new_oauth_state(portal_return=PORTAL_CALLBACK)
    with pytest.raises(ValueError, match="portal_oauth_state_incomplete"):
        voice_auth.new_oauth_state(portal_state="p" * 48)
    with pytest.raises(ValueError, match="portal_oauth_return_not_allowed"):
        voice_auth.new_oauth_state(
            portal_return="https://evil.example/api/auth/google/callback",
            portal_state="p" * 48,
        )
    with pytest.raises(ValueError, match="portal_oauth_state_invalid"):
        voice_auth.new_oauth_state(portal_return=PORTAL_CALLBACK, portal_state="short")


def test_portal_handoff_is_hashed_short_lived_and_one_use():
    db, collection = _db_mock()
    portal_state = "s" * 48
    with patch.object(voice_auth, "_portal_db", return_value=db):
        code = voice_auth.create_portal_oauth_handoff(
            email="rlopez@innerchispa.us",
            username="rlopez",
            google_sub="google-sub-rlopez",
            display_name="Rafael López",
            portal_state=portal_state,
        )
    inserted = collection.insert_one.call_args.args[0]
    assert code and code not in inserted.values()
    assert inserted["code_hash"] == hashlib.sha256(code.encode("utf-8")).hexdigest()
    assert inserted["portal_state_hash"] == hashlib.sha256(portal_state.encode("utf-8")).hexdigest()
    assert inserted["email"] == "rlopez@innerchispa.us"
    assert inserted["username"] == "rlopez"
    assert inserted["expires_at"] - inserted["created_at"] == timedelta(
        seconds=voice_auth.PORTAL_HANDOFF_TTL_SECONDS
    )

    collection.find_one_and_delete.return_value = inserted
    with patch.object(voice_auth, "_portal_db", return_value=db):
        consumed = voice_auth.consume_portal_oauth_handoff(code, portal_state)
    assert consumed == inserted
    query = collection.find_one_and_delete.call_args.args[0]
    assert query["code_hash"] == inserted["code_hash"]
    assert query["portal_state_hash"] == inserted["portal_state_hash"]
    assert query["expires_at"]["$gt"] == pytest.approx(
        datetime.now(timezone.utc), abs=timedelta(seconds=2)
    )
    assert set(query["email"]["$in"]) == OWNER_EMAILS


def test_portal_handoff_rejects_non_owner_identity():
    db, _ = _db_mock()
    with patch.object(voice_auth, "_portal_db", return_value=db):
        with pytest.raises(ValueError, match="portal_google_identity_not_allowed"):
            voice_auth.create_portal_oauth_handoff(
                email="attacker@example.com",
                username="attacker",
                google_sub="google-sub-attacker",
                display_name="Attacker",
                portal_state="s" * 48,
            )
        assert voice_auth.consume_portal_oauth_handoff("", "s" * 48) is None
        assert voice_auth.consume_portal_oauth_handoff("code", "short") is None
    db.__getitem__.assert_not_called()


@pytest.mark.parametrize(
    ("username", "email"),
    [("rlopez", "rlopez@innerchispa.us"), ("rafagye", "rafagye@gmail.com")],
)
def test_both_owner_emails_resolve_to_admin_catalog(username, email):
    portal_server.app.dependency_overrides[portal_server.get_current_user] = lambda: username
    with patch.object(
        portal_server,
        "get_user_record",
        return_value={"role": "admin", "google_email": email},
    ):
        response = TestClient(portal_server.app).get("/api/home/catalog")
    assert response.status_code == 200
    payload = response.json()
    assert payload["user"]["level"] == "admin"
    sections = {section["id"]: section for section in payload["sections"]}
    assert "accounting" in sections
    assert {item["id"] for item in sections["accounting"]["items"]} == {
        "pcdoctor-accounting",
        "urbanization-accounting",
    }


@pytest.mark.parametrize(
    ("username", "record"),
    [
        ("rlopez", {"role": "admin", "google_email": "attacker@example.com"}),
        ("rlopez", {"role": "admin"}),
        ("rlopez", {"role": "user", "google_email": "rlopez@innerchispa.us"}),
        ("guest", {"role": "admin", "google_email": "rlopez@innerchispa.us"}),
    ],
)
def test_catalog_does_not_grant_admin_from_role_or_username_alone(username, record):
    portal_server.app.dependency_overrides[portal_server.get_current_user] = lambda: username
    with patch.object(portal_server, "get_user_record", return_value=record):
        response = TestClient(portal_server.app).get("/api/home/catalog")
    assert response.status_code == 200
    payload = response.json()
    assert payload["user"]["level"] != "admin"
    assert "accounting" not in {section["id"] for section in payload["sections"]}


def test_sensitive_status_api_denies_non_admin():
    portal_server.app.dependency_overrides[portal_server.get_current_user] = lambda: "guest"
    with patch.object(portal_server, "get_user_record", return_value={"role": "user"}):
        response = TestClient(portal_server.app).get("/api/portal/overview")
    assert response.status_code == 403


def test_public_registration_is_disabled():
    response = TestClient(portal_server.app).post("/api/auth/register")
    assert response.status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "same-origin"},
        {"Origin": "null", "Sec-Fetch-Site": "same-origin"},
        {"Referer": "https://inneros.innerchispa.us/"},
    ],
)
def test_logout_accepts_same_origin_browser_metadata_without_origin_header(headers):
    db, _ = _db_mock()
    client = TestClient(portal_server.app, base_url="https://inneros.innerchispa.us")
    client.cookies.set("session_token", "synthetic-session-token")
    with patch.object(portal_server, "get_db", return_value=db):
        response = client.post("/api/auth/logout", headers=headers, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    db.sessions.delete_one.assert_called_once_with({"session_token": "synthetic-session-token"})


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "null", "Sec-Fetch-Site": "cross-site"},
        {"Origin": "null"},
        {"Referer": "https://evil.example/"},
        {},
    ],
)
def test_logout_rejects_cross_site_or_unmarked_form_posts(headers):
    db, _ = _db_mock()
    client = TestClient(portal_server.app, base_url="https://inneros.innerchispa.us")
    client.cookies.set("session_token", "synthetic-session-token")
    with patch.object(portal_server, "get_db", return_value=db):
        response = client.post("/api/auth/logout", headers=headers, follow_redirects=False)
    assert response.status_code == 403
    db.sessions.delete_one.assert_not_called()


def test_google_start_redirects_to_voice_handoff_for_public_host():
    db, collection = _db_mock()
    client = TestClient(portal_server.app, base_url="https://inneros.innerchispa.us")
    with patch.object(portal_server, "get_db", return_value=db):
        response = client.get("/api/auth/google/start", follow_redirects=False)
    assert response.status_code == 302
    location = response.headers["location"]
    assert location.startswith("https://voz.pcdoctor.ai/api/voice/auth/google?")
    assert "portal_return=https%3A%2F%2Finneros.innerchispa.us%2Fapi%2Fauth%2Fgoogle%2Fcallback" in location
    state = response.cookies.get("portal_oauth_state")
    assert state and len(state) >= 32
    collection.insert_one.assert_called_once()
    assert "state_hash" in collection.insert_one.call_args.args[0]


def test_google_start_rejects_untrusted_host():
    client = TestClient(portal_server.app, base_url="https://evil.example")
    response = client.get("/api/auth/google/start", follow_redirects=False)
    assert response.status_code == 400


def test_google_exchange_rejects_wrong_origin():
    client = TestClient(portal_server.app, base_url="https://inneros.innerchispa.us")
    client.cookies.set("portal_oauth_state", "x" * 48, path="/api/auth/google")
    response = client.post(
        "/api/auth/google/exchange",
        headers={"Origin": "https://evil.example"},
        json={"code": "synthetic", "state": "x" * 48},
    )
    assert response.status_code == 403


@pytest.mark.parametrize(
    ("email", "username"),
    [("rlopez@innerchispa.us", "rlopez"), ("rafagye@gmail.com", "rafagye")],
)
def test_google_exchange_issues_admin_session_only_for_owner(email, username):
    db, collection = _db_mock()
    collection.find_one_and_delete.return_value = {"state_hash": "synthetic"}
    state = "z" * 48
    handoff = {
        "username": username,
        "email": email,
        "google_sub": f"google-sub-{username}",
        "display_name": "Rafael",
    }
    client = TestClient(portal_server.app, base_url="https://inneros.innerchispa.us")
    with patch.object(portal_server, "get_db", return_value=db), patch.object(
        portal_server._voice_auth, "consume_portal_oauth_handoff", return_value=handoff
    ):
        client.cookies.set("portal_oauth_state", state, path="/api/auth/google")
        response = client.post(
            "/api/auth/google/exchange",
            headers={"Origin": "https://inneros.innerchispa.us"},
            json={"code": "synthetic-one-time-code", "state": state},
        )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "user": username}
    assert response.cookies.get("session_token")
    patch_args = db.users.update_one.call_args.args
    assert patch_args[0] == {"username": username}
    update = patch_args[1]
    assert update["$set"]["role"] == "admin"
    assert update["$set"]["google_email"] == email
    assert update["$set"]["auth_provider"] == "google"
    assert update["$setOnInsert"]["local_auth_enabled"] is False


def test_voice_gateway_start_binds_signed_state_to_allowlisted_portal():
    client = TestClient(voice_gateway.app, base_url="https://voz.pcdoctor.ai")
    state = _voice_start(client, "q" * 48)
    payload = voice_gateway.voice_auth.oauth_state_payload(state)
    assert payload is not None
    assert payload["flow"] == "inneros_portal"
    assert payload["portal_return"] == PORTAL_CALLBACK
    assert payload["portal_state"] == "q" * 48


def test_voice_gateway_callback_returns_one_use_code_in_fragment_only():
    client = TestClient(voice_gateway.app, base_url="https://voz.pcdoctor.ai")
    portal_state = "r" * 48
    state = _voice_start(client, portal_state)
    google_user = {
        "email": "rlopez@innerchispa.us",
        "display_name": "Rafael López",
        "google_sub": "google-sub-rlopez",
    }
    profile = {"username": "rlopez", "status": "approved"}
    with patch.object(voice_gateway.voice_auth, "exchange_google_code", return_value=google_user), patch.object(
        voice_gateway.voice_auth, "ensure_google_access", return_value=(profile, False)
    ), patch.object(
        voice_gateway.voice_auth, "create_portal_oauth_handoff", return_value="one-time-code"
    ) as create_handoff:
        response = client.get(
            "/api/voice/auth/google/callback",
            params={"code": "synthetic-google-code", "state": state},
            follow_redirects=False,
        )
    assert response.status_code == 302
    location = response.headers["location"]
    assert location.startswith(PORTAL_CALLBACK + "#")
    fragment = parse_qs(urlparse(location).fragment)
    assert fragment == {"code": ["one-time-code"], "state": [portal_state]}
    assert "code=" not in urlparse(location).query
    create_handoff.assert_called_once()


def test_voice_gateway_callback_denies_third_google_identity_without_handoff():
    client = TestClient(voice_gateway.app, base_url="https://voz.pcdoctor.ai")
    portal_state = "t" * 48
    state = _voice_start(client, portal_state)
    attacker = {
        "email": "attacker@example.com",
        "display_name": "Attacker",
        "google_sub": "google-sub-attacker",
    }
    with patch.object(voice_gateway.voice_auth, "exchange_google_code", return_value=attacker), patch.object(
        voice_gateway.voice_auth, "ensure_google_access"
    ) as ensure_access, patch.object(
        voice_gateway.voice_auth, "create_portal_oauth_handoff"
    ) as create_handoff:
        response = client.get(
            "/api/voice/auth/google/callback",
            params={"code": "synthetic-google-code", "state": state},
            follow_redirects=False,
        )
    assert response.status_code == 302
    location = response.headers["location"]
    assert location.startswith(PORTAL_CALLBACK + "#")
    fragment = parse_qs(urlparse(location).fragment)
    assert fragment["error"] == ["google_identity_not_allowed"]
    assert fragment["state"] == [portal_state]
    ensure_access.assert_not_called()
    create_handoff.assert_not_called()
