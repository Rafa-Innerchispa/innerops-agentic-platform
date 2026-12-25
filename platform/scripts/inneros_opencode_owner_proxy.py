#!/usr/bin/env python3
"""InnerOS Development Studio gateway for OpenCode (private LAN/Tailscale).

Browser login uses the canonical InnerOS user store + central SSO sessions.
OpenCode stays on loopback; its service credential never reaches the browser.
HTTP responses stream (SSE/NDJSON) and WebSocket upgrades are tunnelled.
"""
from __future__ import annotations

import asyncio
import base64
import html
import json
import logging
import os
import re
import secrets
import signal
import ssl
import sys
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

import aiohttp
from aiohttp import ClientSession, ClientTimeout, WSMsgType, web
from pymongo import MongoClient

from inneros_core_runtime import oauth_store

LOG = logging.getLogger("inneros.devstudio.gateway")
UPSTREAM = os.getenv("INNEROS_OPENCODE_UPSTREAM", "http://127.0.0.1:8787").rstrip("/")
BIND_HOSTS = [h.strip() for h in os.getenv("INNEROS_OPENCODE_PROXY_BIND", "127.0.0.1").split(",") if h.strip()]
BIND_PORT = int(os.getenv("INNEROS_OPENCODE_PROXY_PORT", "8788"))
SERVICE_JSON = Path(os.getenv("INNEROS_OPENCODE_SERVICE_JSON", str(Path.home() / ".config" / "opencode" / "service.json")))
SERVICE_USER = os.getenv("INNEROS_OPENCODE_SERVICE_USER", "opencode")
COOKIE_NAME = "inneros_devstudio_session"
COOKIE_SECURE_MODE = os.getenv("INNEROS_DEVSTUDIO_COOKIE_SECURE", "auto").strip().lower()
SESSION_MAX_AGE = int(os.getenv("INNEROS_DEVSTUDIO_SESSION_MAX_AGE_SEC", str(12 * 3600)))
ALLOWED_ROLES = {r.strip().lower() for r in os.getenv("INNEROS_DEVSTUDIO_ALLOWED_ROLES", "admin,tech").split(",") if r.strip()}
OWNER_USERS = {u.strip().lower() for u in os.getenv("INNEROS_DEVSTUDIO_OWNER_USERS", "rlopez").split(",") if u.strip()}
TLS_CERT = os.getenv("INNEROS_DEVSTUDIO_TLS_CERT", "").strip()
TLS_KEY = os.getenv("INNEROS_DEVSTUDIO_TLS_KEY", "").strip()
LOGIN_WINDOW_SEC = 300
LOGIN_MAX_FAILURES = 5

_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"}
_STRIP_REQ = _HOP | {"host", "cookie", "authorization", "x-inneros-owner-token", "content-length", "forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip"}
_SENSITIVE = ("/api/credential", "/api/experimental/secret", "/api/integration")
_RO_DENY = _SENSITIVE + ("/api/config", "/api/experimental/config", "/api/pty", "/api/shell", "/api/experimental/persistent-pty", "/api/worktree", "/api/fs", "/api/experimental/fs", "/api/session", "/api/permission", "/api/debug", "/api/experimental/machine")
_login_failures: dict[str, deque[float]] = defaultdict(deque)
_csrf_tokens: dict[str, str] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def _upstream_authorization() -> str:
    """Read OpenCode service credential on demand; never log its value."""
    data = json.loads(SERVICE_JSON.read_text(encoding="utf-8"))
    password = str(data.get("password") or "")
    if not password:
        raise RuntimeError("opencode_service_password_missing")
    raw = f"{SERVICE_USER}:{password}".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


def _cookie_secure(request: web.Request) -> bool:
    if COOKIE_SECURE_MODE in {"1", "true", "yes", "always", "on"}:
        return True
    if COOKIE_SECURE_MODE in {"0", "false", "no", "never", "off"}:
        return False
    return bool(request.secure or request.headers.get("X-Forwarded-Proto", "").lower() == "https")


def _safe_next(value: str | None) -> str:
    candidate = (value or "/").strip()
    if not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate or any(ord(ch) < 32 for ch in candidate):
        return "/"
    parts = urlsplit(candidate)
    if parts.scheme or parts.netloc or parts.path.startswith("/login") or parts.path.startswith("/__inneros/"):
        return "/"
    return candidate


def _audit(event: str, **fields: Any) -> None:
    safe = " ".join(f"{k}={str(v).replace(chr(10), '')[:300]}" for k, v in fields.items())
    LOG.info("audit event=%s %s", event, safe)


def _page(title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer"><title>{html.escape(title)}</title>
<style>
:root{{color-scheme:dark;--bg:#0b1020;--card:#121a2e;--line:#253252;--text:#e8eefc;--muted:#9fb0d0;--accent:#5eead4;--danger:#fca5a5}}
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:grid;place-items:center;background:radial-gradient(circle at 20% 10%,#172554 0,transparent 45%),var(--bg);color:var(--text);font:15px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;padding:24px}}
.card{{width:min(420px,100%);background:var(--card);border:1px solid var(--line);border-radius:18px;padding:32px;box-shadow:0 24px 70px #0008}}
.brand{{display:flex;align-items:center;gap:10px;color:var(--accent);font-weight:700;letter-spacing:.04em;text-transform:uppercase;font-size:12px}}.dot{{width:9px;height:9px;border-radius:50%;background:var(--accent);box-shadow:0 0 14px var(--accent)}}
h1{{margin:14px 0 6px;font-size:25px;line-height:1.2}}p{{margin:0 0 20px;color:var(--muted)}}
label{{display:block;font-size:13px;color:var(--muted);margin:14px 0 6px}}input[type=text],input[type=password]{{width:100%;padding:12px 13px;border-radius:10px;border:1px solid var(--line);background:#0b1224;color:var(--text);font:inherit;outline:none}}input:focus{{border-color:var(--accent);box-shadow:0 0 0 3px #5eead433}}
button{{width:100%;margin-top:22px;padding:12px 16px;border:0;border-radius:10px;background:var(--accent);color:#06211d;font:inherit;font-weight:700;cursor:pointer}}button:hover{{filter:brightness(1.08)}}
.error{{background:#3b1418;border:1px solid #7f1d1d;color:var(--danger);padding:11px 13px;border-radius:10px;margin-bottom:8px}}.ok{{background:#0d332a;border:1px solid #115e59;color:#99f6e4;padding:11px 13px;border-radius:10px;margin-bottom:8px}}
.meta{{margin-top:22px;padding-top:16px;border-top:1px solid var(--line);font-size:12px;color:var(--muted)}}a{{color:var(--accent)}}.secondary{{display:inline-block;width:auto;margin-top:14px;background:transparent;color:var(--accent);border:1px solid var(--line);text-decoration:none;padding:10px 14px;border-radius:10px}}
</style></head><body><main class="card">{body}</main></body></html>"""


def _login_html(next_path: str, *, error: str = "", notice: str = "") -> str:
    err = f'<div class="error" role="alert">{html.escape(error)}</div>' if error else ""
    ok = f'<div class="ok" role="status">{html.escape(notice)}</div>' if notice else ""
    body = f"""<div class="brand"><span class="dot"></span>InnerOS</div>
<h1>Development Studio</h1><p>Acceso privado al entorno agéntico. Inicia sesión con tu cuenta InnerOS.</p>
{ok}{err}
<form method="post" action="/login" autocomplete="on">
<input type="hidden" name="next" value="{html.escape(next_path)}">
<label for="username">Usuario InnerOS</label><input id="username" name="username" type="text" autocomplete="username" autocapitalize="none" spellcheck="false" required maxlength="128" autofocus>
<label for="password">Contraseña</label><input id="password" name="password" type="password" autocomplete="current-password" required maxlength="1024">
<button type="submit">Iniciar sesión</button></form>
<div class="meta">Sesión central InnerOS · solo LAN / Tailscale · sin exposición pública</div>"""
    return _page("InnerOS Development Studio — Iniciar sesión", body)


def _logout_html(username: str, csrf: str) -> str:
    body = f"""<div class="brand"><span class="dot"></span>InnerOS</div>
<h1>¿Cerrar sesión?</h1><p>Sesión activa como <strong>{html.escape(username)}</strong>. Se revocará la sesión central y el navegador volverá al inicio de sesión.</p>
<form method="post" action="/__inneros/logout"><input type="hidden" name="csrf" value="{html.escape(csrf)}"><button type="submit">Cerrar sesión</button></form>
<a class="secondary" href="/">Volver a Development Studio</a>"""
    return _page("InnerOS Development Studio — Cerrar sesión", body)


def _get_session(request: web.Request) -> dict[str, Any] | None:
    sid = request.cookies.get(COOKIE_NAME)
    if not sid or len(sid) > 256:
        return None
    try:
        sess = oauth_store.get_sso_session(sid)
    except Exception as exc:
        LOG.error("session_lookup_failed error=%s", type(exc).__name__)
        return None
    if not sess:
        return None
    created = _as_utc(sess.get("created_at"))
    if created and (_now() - created).total_seconds() > SESSION_MAX_AGE:
        try:
            oauth_store.revoke_sso_session(sid)
        except Exception:
            pass
        return None
    return sess


def _effective_role(sess: dict[str, Any]) -> str:
    username = str(sess.get("username") or "").lower()
    if username in OWNER_USERS:
        return "admin"
    return str(sess.get("role") or "").lower()


def _csrf_for(sid: str) -> str:
    token = _csrf_tokens.get(sid)
    if not token:
        token = secrets.token_urlsafe(32)
        _csrf_tokens[sid] = token
    return token


def _rbac_denied(role: str, method: str, path: str) -> bool:
    if role in {"admin", "owner"}:
        return False
    if role == "tech":
        if any(path.startswith(p) for p in _SENSITIVE):
            return True
        if path.startswith("/api/config") or path.startswith("/api/experimental/config"):
            return method.upper() not in {"GET", "HEAD", "OPTIONS"}
        return False
    if role in {"user", "viewer"}:
        if method.upper() not in {"GET", "HEAD", "OPTIONS"}:
            return True
        return any(path.startswith(p) for p in _RO_DENY)
    return True


def _upstream_headers(request: web.Request, *, websocket: bool = False) -> dict[str, str]:
    headers: dict[str, str] = {}
    for key, value in request.headers.items():
        low = key.lower()
        if low in _STRIP_REQ or (websocket and low.startswith("sec-websocket-")) or low == "origin":
            continue
        headers[key] = value
    headers["Authorization"] = _upstream_authorization()
    headers["Origin"] = UPSTREAM
    headers["X-Forwarded-Host"] = request.host
    headers["X-Forwarded-Proto"] = request.scheme
    headers["X-Forwarded-For"] = request.remote or ""
    if websocket:
        headers["Upgrade"] = "websocket"
        headers["Connection"] = "Upgrade"
    return headers


def _rewrite_location(location: str, request: web.Request) -> str:
    try:
        up = urlsplit(UPSTREAM)
        loc = urlsplit(location)
        if loc.scheme in {"http", "https"} and loc.hostname in {"127.0.0.1", "localhost", up.hostname} and loc.port == up.port:
            return urlunsplit((request.scheme, request.host, loc.path, loc.query, loc.fragment))
    except Exception:
        pass
    return location


def _security_headers(resp: web.Response) -> web.Response:
    resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


async def healthz(request: web.Request) -> web.Response:
    upstream_ok = False
    detail = "unavailable"
    try:
        async with request.app["client"].get(UPSTREAM + "/api/info", headers={"Authorization": _upstream_authorization()}, timeout=ClientTimeout(total=3)) as resp:
            upstream_ok = resp.status == 200
            detail = "ok" if upstream_ok else f"http_{resp.status}"
    except Exception as exc:
        detail = type(exc).__name__
    return web.json_response({"ok": upstream_ok, "service": "inneros-development-studio-gateway", "auth": "inneros-sso", "upstream": detail, "version": "2.0"}, status=200 if upstream_ok else 503)


async def login_get(request: web.Request) -> web.Response:
    next_path = _safe_next(request.query.get("next"))
    if _get_session(request):
        raise web.HTTPSeeOther(next_path)
    notice = "Sesión cerrada correctamente." if request.query.get("logged_out") == "1" else ""
    return _security_headers(web.Response(text=_login_html(next_path, notice=notice), content_type="text/html"))


async def login_post(request: web.Request) -> web.Response:
    ip = request.remote or "unknown"
    now = time.monotonic()
    attempts = _login_failures[ip]
    while attempts and now - attempts[0] > LOGIN_WINDOW_SEC:
        attempts.popleft()
    if len(attempts) >= LOGIN_MAX_FAILURES:
        retry = max(1, int(LOGIN_WINDOW_SEC - (now - attempts[0])))
        resp = _security_headers(web.Response(text=_login_html("/", error="Demasiados intentos. Espera unos minutos antes de reintentar."), status=429, content_type="text/html"))
        resp.headers["Retry-After"] = str(retry)
        return resp
    try:
        form = await request.post()
        username = str(form.get("username") or "").strip()[:128]
        password = str(form.get("password") or "")[:1024]
        next_path = _safe_next(str(form.get("next") or "/"))
    except Exception:
        return _security_headers(web.Response(text=_login_html("/", error="Solicitud inválida."), status=400, content_type="text/html"))
    user = None
    if username and password:
        try:
            user = await asyncio.to_thread(authenticate_user, request.app["users_db"], username, password)
        except Exception as exc:
            LOG.error("login_backend_error error=%s", type(exc).__name__)
            user = None
    if not user:
        attempts.append(time.monotonic())
        _audit("login_failed", user=username[:64] or "-", ip=ip)
        await asyncio.sleep(0.25)
        return _security_headers(web.Response(text=_login_html(next_path, error="Credenciales inválidas."), status=401, content_type="text/html"))
    role = "admin" if username.lower() in OWNER_USERS else str(user.get("role") or "").lower()
    if role not in ALLOWED_ROLES and role not in {"admin", "owner"}:
        _audit("login_forbidden", user=username, role=role or "-", ip=ip)
        await asyncio.sleep(0.25)
        return _security_headers(web.Response(text=_login_html(next_path, error="Tu cuenta InnerOS no tiene permiso para Development Studio."), status=403, content_type="text/html"))
    attempts.clear()
    try:
        sess = await asyncio.to_thread(oauth_store.create_sso_session, username=username, role=role, display_name=user.get("display_name") or username)
    except Exception as exc:
        LOG.error("session_create_failed error=%s", type(exc).__name__)
        return _security_headers(web.Response(text=_login_html(next_path, error="No se pudo crear la sesión. Inténtalo de nuevo."), status=503, content_type="text/html"))
    sid = str(sess["session_id"])
    _csrf_for(sid)
    _audit("login_ok", user=username, role=role, ip=ip)
    resp = web.HTTPSeeOther(next_path)
    resp.set_cookie(COOKIE_NAME, sid, max_age=SESSION_MAX_AGE, path="/", httponly=True, secure=_cookie_secure(request), samesite="Lax")
    resp.headers["Cache-Control"] = "no-store"
    return resp


def authenticate_user(users_db: Any, username: str, password: str) -> dict[str, Any] | None:
    """Canonical InnerOS credential check (scrypt verify + legacy auto-upgrade)."""
    user = users_db.users.find_one({"username": username})
    if not user or user.get("oauth_enabled") is False:
        return None
    if not oauth_store.verify_and_upgrade_password(user, password, users_db):
        return None
    return user


async def whoami(request: web.Request) -> web.Response:
    sess = _get_session(request)
    if not sess:
        return web.json_response({"ok": False, "error": "authentication_required"}, status=401)
    return web.json_response({"ok": True, "username": sess.get("username"), "display_name": sess.get("display_name"), "role": _effective_role(sess)})


async def logout_get(request: web.Request) -> web.Response:
    sess = _get_session(request)
    if not sess:
        raise web.HTTPSeeOther("/login")
    sid = request.cookies.get(COOKIE_NAME) or ""
    return _security_headers(web.Response(text=_logout_html(str(sess.get("username") or ""), _csrf_for(sid)), content_type="text/html"))


async def logout_post(request: web.Request) -> web.Response:
    sess = _get_session(request)
    sid = request.cookies.get(COOKIE_NAME) or ""
    if not sess:
        raise web.HTTPSeeOther("/login")
    try:
        form = await request.post()
        supplied = str(form.get("csrf") or "")
    except Exception:
        supplied = ""
    expected = _csrf_tokens.get(sid, "")
    if not expected or not secrets.compare_digest(supplied, expected):
        return web.Response(status=403, text="CSRF inválido")
    try:
        await asyncio.to_thread(oauth_store.revoke_sso_session, sid)
    except Exception as exc:
        LOG.error("session_revoke_failed error=%s", type(exc).__name__)
        return web.Response(status=503, text="No se pudo cerrar la sesión")
    _csrf_tokens.pop(sid, None)
    _audit("logout", user=sess.get("username"), role=_effective_role(sess), ip=request.remote or "-")
    resp = web.HTTPSeeOther("/login?logged_out=1")
    resp.del_cookie(COOKIE_NAME, path="/")
    return resp


async def _proxy_websocket(request: web.Request, sess: dict[str, Any]) -> web.StreamResponse:
    headers = _upstream_headers(request, websocket=True)
    protocols = request.headers.getall("Sec-WebSocket-Protocol", [])
    ws_url = ("wss://" if UPSTREAM.startswith("https://") else "ws://") + UPSTREAM.split("://", 1)[1] + request.raw_path
    server_ws = web.WebSocketResponse(heartbeat=30.0, autoping=True, max_msg_size=0, protocols=protocols)
    await server_ws.prepare(request)
    try:
        async with request.app["client"].ws_connect(ws_url, headers=headers, protocols=protocols, autoping=True, heartbeat=30.0, max_msg_size=0, compress=0) as upstream_ws:
            async def client_to_upstream() -> None:
                async for msg in server_ws:
                    if msg.type == WSMsgType.TEXT:
                        await upstream_ws.send_str(msg.data)
                    elif msg.type == WSMsgType.BINARY:
                        await upstream_ws.send_bytes(msg.data)
                    elif msg.type in {WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED, WSMsgType.ERROR}:
                        break
                if not upstream_ws.closed:
                    await upstream_ws.close()

            async def upstream_to_client() -> None:
                async for msg in upstream_ws:
                    if msg.type == WSMsgType.TEXT:
                        await server_ws.send_str(msg.data)
                    elif msg.type == WSMsgType.BINARY:
                        await server_ws.send_bytes(msg.data)
                    elif msg.type in {WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED, WSMsgType.ERROR}:
                        break
                if not server_ws.closed:
                    await server_ws.close()

            tasks = [asyncio.create_task(client_to_upstream()), asyncio.create_task(upstream_to_client())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                exc = task.exception()
                if exc:
                    LOG.warning("websocket_stream_error user=%s error=%s", sess.get("username"), type(exc).__name__)
    except Exception as exc:
        LOG.warning("websocket_upstream_error user=%s error=%s", sess.get("username"), type(exc).__name__)
        if not server_ws.closed:
            await server_ws.close(code=1011, message=b"upstream_unavailable")
    return server_ws


async def _proxy_http(request: web.Request, sess: dict[str, Any]) -> web.StreamResponse:
    headers = _upstream_headers(request)
    url = UPSTREAM + request.raw_path
    timeout = ClientTimeout(total=None, sock_connect=5, sock_read=None if request.path == "/api/event" else 300)
    data: Any = request.content.iter_chunked(65536) if request.can_read_body else None
    try:
        async with request.app["client"].request(request.method, url, headers=headers, data=data, allow_redirects=False, timeout=timeout, auto_decompress=False) as upstream_resp:
            out_headers: dict[str, str] = {}
            for key, value in upstream_resp.headers.items():
                low = key.lower()
                if low in _HOP or low in {"set-cookie", "content-length"}:
                    continue
                if low == "location":
                    value = _rewrite_location(value, request)
                out_headers[key] = value
            out_headers.setdefault("X-Content-Type-Options", "nosniff")
            response = web.StreamResponse(status=upstream_resp.status, reason=upstream_resp.reason, headers=out_headers)
            await response.prepare(request)
            if request.method == "HEAD" or upstream_resp.status in {204, 304}:
                await response.write_eof()
                return response
            async for chunk in upstream_resp.content.iter_chunked(16384):
                if chunk:
                    await response.write(chunk)
            await response.write_eof()
            return response
    except (asyncio.TimeoutError, TimeoutError):
        LOG.warning("upstream_timeout user=%s method=%s path=%s", sess.get("username"), request.method, request.path)
        return web.json_response({"ok": False, "error": "upstream_timeout"}, status=504)
    except Exception as exc:
        LOG.warning("upstream_error user=%s method=%s path=%s error=%s", sess.get("username"), request.method, request.path, type(exc).__name__)
        return web.json_response({"ok": False, "error": "upstream_unavailable"}, status=502)


def _panel_headers(script: bool = False) -> dict[str, str]:
    csp = "default-src 'none'; " + ("script-src 'self'; connect-src 'self'; " if script else "") + "style-src 'unsafe-inline'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    return {"Content-Security-Policy": csp, "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}


def _panel_role_ok(sess: dict[str, Any]) -> bool:
    role = _effective_role(sess)
    return role in ALLOWED_ROLES or role in {"admin", "owner"}


async def panel_js(request: web.Request) -> web.Response:
    from inneros_devstudio_home import PANEL_JS
    return web.Response(body=PANEL_JS, content_type="application/javascript", charset="utf-8", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


async def panel_advanced(request: web.Request) -> web.Response:
    from inneros_launchpad import render as _render_advanced
    return web.Response(body=_render_advanced(), content_type="text/html", charset="utf-8", headers=_panel_headers(False))


async def panel_ask(request: web.Request) -> web.Response:
    sess = _get_session(request)
    if not sess:
        return web.json_response({"ok": False, "error": "authentication_required", "login": "/login?next=/panel"}, status=401)
    if not _panel_role_ok(sess):
        return web.json_response({"ok": False, "error": "role_not_allowed"}, status=403)
    try:
        data = await request.json()
        prompt = str((data or {}).get("prompt") or "").strip()
    except Exception:
        return web.json_response({"ok": False, "error": "invalid_json"}, status=400)
    if not prompt or len(prompt) > 4000:
        return web.json_response({"ok": False, "error": "prompt_required_max_4000"}, status=400)
    workspace = "/home/rlopez/inneros/inneros_core/var/devstudio_panel_workspace"
    try:
        __import__("pathlib").Path(workspace).mkdir(parents=True, exist_ok=True)
        headers = {"Authorization": _upstream_authorization(), "Content-Type": "application/json", "Origin": UPSTREAM}
        title = "Panel · " + " ".join(prompt.split())[:70]
        async with request.app["client"].post(UPSTREAM + "/api/session", headers=headers, json={"title": title, "location": {"directory": workspace}}) as r:
            if r.status != 200:
                return web.json_response({"ok": False, "error": "session_create_failed", "upstream_status": r.status}, status=502)
            created = await r.json()
        sid = str(((created.get("data") or {}).get("id")) or "")
        if not sid.startswith("ses_"):
            return web.json_response({"ok": False, "error": "session_id_missing"}, status=502)
        async with request.app["client"].post(UPSTREAM + f"/api/session/{sid}/prompt", headers=headers, json={"text": prompt}) as r:
            if r.status != 200:
                return web.json_response({"ok": False, "error": "prompt_dispatch_failed", "upstream_status": r.status, "session_id": sid}, status=502)
        _audit("panel_prompt", user=sess.get("username"), role=_effective_role(sess), session=sid, chars=len(prompt))
        return web.json_response({"ok": True, "session_id": sid})
    except Exception as exc:
        LOG.warning("panel_ask_error error=%s", type(exc).__name__)
        return web.json_response({"ok": False, "error": "assistant_unavailable"}, status=502)


async def panel_result(request: web.Request) -> web.Response:
    sess = _get_session(request)
    if not sess:
        return web.json_response({"ok": False, "error": "authentication_required"}, status=401)
    if not _panel_role_ok(sess):
        return web.json_response({"ok": False, "error": "role_not_allowed"}, status=403)
    sid = request.query.get("session_id", "").strip()
    if not sid.startswith("ses_") or len(sid) > 80 or not all(c.isalnum() or c in "_-" for c in sid):
        return web.json_response({"ok": False, "error": "invalid_session_id"}, status=400)
    try:
        headers = {"Authorization": _upstream_authorization(), "Origin": UPSTREAM}
        async with request.app["client"].get(UPSTREAM + f"/api/session/{sid}/message", headers=headers) as r:
            if r.status != 200:
                return web.json_response({"ok": False, "error": "result_lookup_failed", "upstream_status": r.status}, status=502)
            payload = await r.json()
        messages = payload.get("data") or []
        done = False
        outcome = None
        texts: list[str] = []
        tools: list[str] = []
        for m in messages if isinstance(messages, list) else []:
            if not isinstance(m, dict):
                continue
            if m.get("type") == "idle":
                done = True
                outcome = m.get("outcome")
            elif m.get("type") == "assistant":
                for part in m.get("content") or []:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "text" and str(part.get("text") or "").strip():
                        texts.append(str(part.get("text")))
                    elif part.get("type") == "tool":
                        state = part.get("state") or {}
                        label = f"{part.get('name') or 'tool'}: {state.get('status') or 'requested'}"
                        if label not in tools:
                            tools.append(label)
        return web.json_response({"ok": True, "done": done, "outcome": outcome, "text": texts[-1] if texts else "", "tools": tools})
    except Exception as exc:
        LOG.warning("panel_result_error error=%s", type(exc).__name__)
        return web.json_response({"ok": False, "error": "assistant_unavailable"}, status=502)


def _task_runtime(request: web.Request):
    return request.app.get("dev_agent_runtime")


async def panel_tasks_list(request: web.Request) -> web.Response:
    sess = _get_session(request)
    if not sess:
        return web.json_response({"ok": False, "error": "authentication_required"}, status=401)
    if not _panel_role_ok(sess):
        return web.json_response({"ok": False, "error": "role_not_allowed"}, status=403)
    rt = _task_runtime(request)
    if rt is None:
        return web.json_response({"ok": False, "error": "agent_runtime_unavailable"}, status=503)
    try:
        limit = int(request.query.get("limit", "30"))
    except Exception:
        limit = 30
    return web.json_response({"ok": True, "tasks": rt.list_tasks(limit=limit)})


async def panel_task_create(request: web.Request) -> web.Response:
    sess = _get_session(request)
    if not sess:
        return web.json_response({"ok": False, "error": "authentication_required"}, status=401)
    if not _panel_role_ok(sess):
        return web.json_response({"ok": False, "error": "role_not_allowed"}, status=403)
    rt = _task_runtime(request)
    if rt is None:
        return web.json_response({"ok": False, "error": "agent_runtime_unavailable"}, status=503)
    try:
        data = await request.json()
        prompt = str((data or {}).get("prompt") or "").strip()
        repo = str((data or {}).get("repo") or "").strip() or "Rafa-Innerchispa/inneros-local-studio"
        title = str((data or {}).get("title") or "").strip() or None
    except Exception:
        return web.json_response({"ok": False, "error": "invalid_json"}, status=400)
    if not prompt or len(prompt) > 8000:
        return web.json_response({"ok": False, "error": "prompt_required_max_8000"}, status=400)
    res = await asyncio.to_thread(rt.create_task, prompt=prompt, repo=repo, owner=str(sess.get("username") or "owner"), title=title)
    if not res.get("ok"):
        return web.json_response(res, status=400)
    _audit("agent_task_created", user=sess.get("username"), task=res["task"]["id"], repo=repo, chars=len(prompt))
    return web.json_response(res, status=201)


async def panel_task_detail(request: web.Request) -> web.Response:
    sess = _get_session(request)
    if not sess:
        return web.json_response({"ok": False, "error": "authentication_required"}, status=401)
    if not _panel_role_ok(sess):
        return web.json_response({"ok": False, "error": "role_not_allowed"}, status=403)
    rt = _task_runtime(request)
    if rt is None:
        return web.json_response({"ok": False, "error": "agent_runtime_unavailable"}, status=503)
    task_id = str(request.match_info.get("task_id") or "")
    if not re.fullmatch(r"dev_[0-9a-f]{12}", task_id):
        return web.json_response({"ok": False, "error": "invalid_task_id"}, status=400)
    task = rt.get_task(task_id)
    if not task:
        return web.json_response({"ok": False, "error": "task_not_found"}, status=404)
    return web.json_response({"ok": True, "task": task})


async def panel_task_action(request: web.Request) -> web.Response:
    sess = _get_session(request)
    if not sess:
        return web.json_response({"ok": False, "error": "authentication_required"}, status=401)
    if not _panel_role_ok(sess):
        return web.json_response({"ok": False, "error": "role_not_allowed"}, status=403)
    rt = _task_runtime(request)
    if rt is None:
        return web.json_response({"ok": False, "error": "agent_runtime_unavailable"}, status=503)
    task_id = str(request.match_info.get("task_id") or "")
    action = str(request.match_info.get("action") or "")
    if not re.fullmatch(r"dev_[0-9a-f]{12}", task_id) or action not in {"approve", "reject", "retry", "cancel", "publish"}:
        return web.json_response({"ok": False, "error": "invalid_task_action"}, status=400)
    try:
        data = await request.json() if request.can_read_body else {}
        note = str((data or {}).get("note") or "").strip()[:500]
    except Exception:
        note = ""
    actor = str(sess.get("username") or "owner")
    fn = {"approve": rt.approve_task, "reject": rt.reject_task, "retry": rt.retry_task, "cancel": rt.cancel_task, "publish": rt.publish_task}[action]
    res = await asyncio.to_thread(fn, task_id, note=note, actor=actor)
    if not res.get("ok"):
        status = 404 if res.get("error") == "task_not_found" else 409
        return web.json_response(res, status=status)
    _audit("agent_task_action", user=actor, task=task_id, action=action, note=note[:120])
    return web.json_response(res)


async def handle_all(request: web.Request) -> web.StreamResponse:
    path = request.path
    if path in {"/panel", "/panel/"} and request.method in {"GET", "HEAD"}:
        try:
            from inneros_devstudio_home import render_home as _render_home
            return web.Response(body=_render_home(), content_type="text/html", charset="utf-8", headers={"Content-Security-Policy": "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'", "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})
        except Exception as exc:
            LOG.error("home_render_failed error=%s", type(exc).__name__)
            return web.Response(status=503, text="Panel temporalmente no disponible")
    is_ws = request.headers.get("Upgrade", "").lower() == "websocket"
    sess = _get_session(request)
    if not sess:
        if is_ws or path.startswith("/api/") or path.startswith("/__inneros/") or request.method not in {"GET", "HEAD"}:
            return web.json_response({"ok": False, "error": "authentication_required"}, status=401)
        raise web.HTTPSeeOther("/login?" + urlencode({"next": request.raw_path}))
    role = _effective_role(sess)
    if role not in ALLOWED_ROLES and role not in {"admin", "owner"}:
        return web.json_response({"ok": False, "error": "role_not_allowed"}, status=403)
    if _rbac_denied(role, request.method, path):
        _audit("rbac_denied", user=sess.get("username"), role=role, method=request.method, path=path)
        return web.json_response({"ok": False, "error": "forbidden_by_role"}, status=403)
    if is_ws:
        return await _proxy_websocket(request, sess)
    return await _proxy_http(request, sess)


async def _on_startup(app: web.Application) -> None:
    app["client"] = ClientSession(auto_decompress=False, connector=aiohttp.TCPConnector(limit=200, enable_cleanup_closed=True))
    oauth_store.get_db()
    app["users_db"] = MongoClient(oauth_store.MONGO_URI)["hackathon_autopilot"]
    _upstream_authorization()
    try:
        from inneros_dev_agent_runtime import DevAgentRuntime
        app["dev_agent_runtime"] = DevAgentRuntime(
            client=app["client"], upstream=UPSTREAM, auth_provider=_upstream_authorization, logger=LOG,
        )
        await app["dev_agent_runtime"].start()
    except Exception as exc:
        LOG.error("dev_agent_runtime_start_failed error=%s detail=%s", type(exc).__name__, str(exc)[:200])
    LOG.info("gateway_start bind=%s port=%s upstream=%s auth=inneros-sso", ",".join(BIND_HOSTS), BIND_PORT, UPSTREAM)


async def _on_cleanup(app: web.Application) -> None:
    rt = app.get("dev_agent_runtime")
    if rt is not None:
        try:
            await rt.stop()
        except Exception:
            pass
    client = app.get("client")
    if client is not None:
        await client.close()


def create_app() -> web.Application:
    app = web.Application(client_max_size=1024 * 1024 * 1024)
    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    app.router.add_get("/healthz", healthz)
    app.router.add_get("/login", login_get)
    app.router.add_post("/login", login_post)
    app.router.add_get("/__inneros/whoami", whoami)
    app.router.add_get("/__inneros/logout", logout_get)
    app.router.add_post("/__inneros/logout", logout_post)
    app.router.add_get("/panel/app.js", panel_js)
    app.router.add_get("/panel/avanzado", panel_advanced)
    app.router.add_post("/panel/api/ask", panel_ask)
    app.router.add_get("/panel/api/result", panel_result)
    app.router.add_get("/panel/api/tasks", panel_tasks_list)
    app.router.add_post("/panel/api/tasks", panel_task_create)
    app.router.add_get("/panel/api/tasks/{task_id}", panel_task_detail)
    app.router.add_post("/panel/api/tasks/{task_id}/{action}", panel_task_action)
    app.router.add_route("*", "/{tail:.*}", handle_all)
    return app


async def _serve() -> None:
    app = create_app()
    runner = web.AppRunner(app, access_log=None, handle_signals=False)
    await runner.setup()
    ssl_ctx = None
    if TLS_CERT and TLS_KEY:
        ssl_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ssl_ctx.load_cert_chain(TLS_CERT, TLS_KEY)
    sites = []
    for host in BIND_HOSTS:
        site = web.TCPSite(runner, host=host, port=BIND_PORT, ssl_context=ssl_ctx, reuse_address=True)
        await site.start()
        sites.append(f"{'https' if ssl_ctx else 'http'}://{host}:{BIND_PORT}")
    LOG.info("listening %s", ", ".join(sites))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGINT", None)):
        if sig is not None:
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:
                pass
    try:
        await stop.wait()
    finally:
        await runner.cleanup()


def main() -> int:
    logging.basicConfig(level=os.getenv("INNEROS_DEVSTUDIO_LOG_LEVEL", "INFO").upper(), stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if not BIND_HOSTS:
        print("INNEROS_OPENCODE_PROXY_BIND vacío", file=sys.stderr)
        return 2
    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
