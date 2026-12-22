#!/usr/bin/env python3
"""Owner-authorized OAuth bootstrap/renewal for OpenCode -> InnerOS MCP router.

State and env files are private (0600) and token values are never printed.
Usage:
  inneros_devstudio_mcp_oauth.py bootstrap --owner rlopez --write-env
  inneros_devstudio_mcp_oauth.py refresh --write-env [--restart-opencode]
  inneros_devstudio_mcp_oauth.py status
"""
from __future__ import annotations
import argparse, base64, hashlib, json, os, secrets, subprocess, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path

from inneros_core_runtime import oauth_store

STATE = Path(os.getenv("INNEROS_DEVSTUDIO_OAUTH_STATE", "/home/rlopez/.config/inneros/devstudio-mcp-oauth.json"))
ENV_FILE = Path(os.getenv("INNEROS_OPENCODE_ENV", "/home/rlopez/data/ralfia/secrets/inneros-opencode.env"))
CLIENT_NAME = "InnerOS Development Studio (OpenCode)"
REDIRECT_URI = "http://127.0.0.1:8789/oauth/callback"
RESOURCE = os.getenv("INNEROS_DEVSTUDIO_OAUTH_RESOURCE", "https://mcp.pcdoctor.ai/router/mcp")
SCOPE = "ralfia:read ralfia:write ralfia:agents"
ENV_KEY = "INNEROS_MCP_ROUTER_ACCESS_TOKEN"


def _atomic_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _load_state() -> dict:
    return json.loads(STATE.read_text(encoding="utf-8"))


def _save_state(state: dict) -> None:
    _atomic_private(STATE, json.dumps(state, ensure_ascii=False, indent=2))


def _update_env(token: str) -> None:
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    out = [ln for ln in lines if not ln.strip().startswith(ENV_KEY + "=") and not ln.strip().startswith("INNEROS_MCP_ROUTER_KEY=")]
    out.append(f"{ENV_KEY}={token}")
    _atomic_private(ENV_FILE, "\n".join(out) + "\n")


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge


def bootstrap(owner: str) -> dict:
    existing = None
    if STATE.exists():
        try:
            existing = _load_state()
        except Exception:
            existing = None
    if existing and existing.get("client_id") and oauth_store.get_client(existing["client_id"]):
        client_id = existing["client_id"]
    else:
        client = oauth_store.create_client({"client_name": CLIENT_NAME, "redirect_uris": [REDIRECT_URI], "scope": SCOPE, "token_endpoint_auth_method": "none"})
        client_id = client["client_id"]
    verifier, challenge = _pkce()
    code = oauth_store.save_auth_code(client_id=client_id, redirect_uri=REDIRECT_URI, scope=SCOPE, username=owner, code_challenge=challenge, code_challenge_method="S256", resource=RESOURCE)
    code_doc = oauth_store.consume_auth_code(code=code, client_id=client_id, redirect_uri=REDIRECT_URI, code_verifier=verifier)
    if not code_doc:
        raise RuntimeError("oauth_code_consume_failed")
    token = oauth_store.issue_access_token(code_doc)
    now = int(time.time())
    state = {"schema": "inneros.devstudio.mcp_oauth.v1", "client_id": client_id, "client_name": CLIENT_NAME, "owner": owner, "resource": RESOURCE, "scope": token.get("scope"), "access_token": token["access_token"], "refresh_token": token["refresh_token"], "obtained_at_epoch": now, "access_expires_at_epoch": now + int(token.get("expires_in") or 0), "refresh_expires_at_epoch": now + int(token.get("refresh_token_expires_in") or 0)}
    _save_state(state)
    return state


def refresh(state: dict) -> dict:
    token = oauth_store.exchange_refresh_token(refresh_token=state["refresh_token"], client_id=state["client_id"])
    if not token:
        raise RuntimeError("oauth_refresh_failed")
    now = int(time.time())
    state.update({"access_token": token["access_token"], "refresh_token": token.get("refresh_token") or state["refresh_token"], "refreshed_at_epoch": now, "access_expires_at_epoch": now + int(token.get("expires_in") or 0), "refresh_expires_at_epoch": now + int(token.get("refresh_token_expires_in") or 0)})
    _save_state(state)
    return state


def _restart_opencode() -> bool:
    res = subprocess.run(["systemctl", "--user", "restart", "inneros-opencode-intel.service"], capture_output=True, text=True, timeout=40)
    return res.returncode == 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bootstrap"); b.add_argument("--owner", default="rlopez"); b.add_argument("--write-env", action="store_true")
    r = sub.add_parser("refresh"); r.add_argument("--write-env", action="store_true"); r.add_argument("--restart-opencode", action="store_true"); r.add_argument("--if-needed", action="store_true"); r.add_argument("--window-hours", type=int, default=24)
    sub.add_parser("status")
    a = ap.parse_args()
    if a.cmd == "bootstrap":
        st = bootstrap(a.owner)
        if a.write_env: _update_env(st["access_token"])
        print(json.dumps({"ok": True, "action": "bootstrap", "owner": st["owner"], "client_id": st["client_id"], "scope": st["scope"], "access_expires_in": st["access_expires_at_epoch"] - int(time.time()), "state_file": str(STATE)}))
        return 0
    st = _load_state()
    if a.cmd == "status":
        now = int(time.time()); tok = oauth_store.validate_access_token(st.get("access_token") or "")
        print(json.dumps({"ok": True, "client_id": st.get("client_id"), "owner": st.get("owner"), "scope": st.get("scope"), "access_valid": bool(tok), "access_expires_in": int(st.get("access_expires_at_epoch") or 0) - now, "refresh_expires_in": int(st.get("refresh_expires_at_epoch") or 0) - now, "state_mode": oct(STATE.stat().st_mode & 0o777)}))
        return 0
    now = int(time.time()); remaining = int(st.get("access_expires_at_epoch") or 0) - now
    if a.if_needed and remaining > a.window_hours * 3600 and oauth_store.validate_access_token(st.get("access_token") or ""):
        print(json.dumps({"ok": True, "action": "refresh_skipped", "access_expires_in": remaining}))
        return 0
    st = refresh(st)
    if a.write_env: _update_env(st["access_token"])
    restarted = _restart_opencode() if a.restart_opencode else None
    print(json.dumps({"ok": True, "action": "refresh", "access_expires_in": st["access_expires_at_epoch"] - int(time.time()), "refresh_expires_in": st["refresh_expires_at_epoch"] - int(time.time()), "env_updated": bool(a.write_env), "opencode_restarted": restarted}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
