"""Human-in-the-loop Playwright browser sessions for headless servers.

The browser runs on the server, while the owner controls it from a LAN/public
broker page. Credentials typed by the owner are sent only to the live page and
are not persisted by this module.
"""

from __future__ import annotations

import base64
import os
import queue
import re
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from raphiia_openai.agents import ag55_browser_ops_agent as ag55

SESSION_ROOT = Path(os.getenv("BROWSER_SESSION_ROOT", "/home/rlopez/data/ralfia/browser_ops/human_sessions"))
DEFAULT_TTL_SECONDS = int(os.getenv("BROWSER_SESSION_TTL_SECONDS", "7200"))
APP_PORT = int(os.getenv("RAPHI_IA_OPENAI_PORT", "8101"))


def _safe_profile(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", (value or "default")[:48])


def _lan_host() -> str:
    env_host = os.getenv("BROWSER_BROKER_LAN_HOST")
    if env_host:
        return env_host
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.settimeout(1)
        probe.connect(("192.168.1.1", 80))
        host = probe.getsockname()[0]
        probe.close()
        if not host.startswith("127."):
            return host
    except Exception:
        pass
    return socket.gethostbyname(socket.gethostname())


def _public_base() -> str:
    return os.getenv("BROWSER_BROKER_PUBLIC_BASE_URL", "").rstrip("/")


@dataclass
class BrowserSession:
    session_id: str
    token: str
    profile: str
    start_url: str
    created_at: float
    expires_at: float
    local_preview: bool = False
    loopback_ports: list[int] | None = None
    pw: Any = None
    context: Any = None
    page: Any = None
    command_queue: queue.Queue = field(default_factory=queue.Queue)
    lock: threading.RLock = field(default_factory=threading.RLock)
    last_error: str = ""
    status: str = "starting"


_sessions: dict[str, BrowserSession] = {}
_registry_lock = threading.RLock()


def _public_session(session: BrowserSession) -> dict[str, Any]:
    base_lan = f"http://{_lan_host()}:{APP_PORT}"
    public = _public_base()
    path = f"/browser/session/{session.session_id}?token={session.token}"
    return {
        "session_id": session.session_id,
        "profile": session.profile,
        "status": session.status,
        "start_url": session.start_url,
        "created_at": session.created_at,
        "expires_at": session.expires_at,
        "agent_local_url": f"http://127.0.0.1:{APP_PORT}{path}",
        "user_lan_url": f"{base_lan}{path}",
        "secure_public_url": f"{public}{path}" if public else "",
        "requires_human_login": True,
        "security": {
            "token_in_url": True,
            "ttl_seconds": int(session.expires_at - session.created_at),
            "credentials_persisted": False,
            "chrome_debug_exposed": False,
        },
    }


def _get_session(session_id: str, token: str) -> BrowserSession | None:
    with _registry_lock:
        session = _sessions.get(session_id)
    if not session or session.token != token:
        return None
    if time.time() > session.expires_at:
        stop_session(session_id, token)
        return None
    return session


def start_session(
    url: str,
    *,
    profile: str = "default",
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    local_preview: bool = False,
    loopback_ports: list[int] | None = None,
) -> dict[str, Any]:
    guard = ag55._url_allowed_result(url, local_preview=local_preview, loopback_ports=loopback_ports)
    if not guard.get("ok"):
        return {"ok": False, "error": "url_not_allowed", "url_guard": guard}
    session_id = f"bs_{secrets.token_hex(8)}"
    token = secrets.token_urlsafe(24)
    now = time.time()
    session = BrowserSession(
        session_id=session_id,
        token=token,
        profile=_safe_profile(profile),
        start_url=url,
        created_at=now,
        expires_at=now + max(300, min(int(ttl_seconds or DEFAULT_TTL_SECONDS), 24 * 3600)),
        local_preview=local_preview,
        loopback_ports=loopback_ports,
    )
    with _registry_lock:
        _sessions[session_id] = session
    thread = threading.Thread(target=_launch_session, args=(session,), daemon=True)
    thread.start()
    return {"ok": True, "session": _public_session(session)}


def _launch_session(session: BrowserSession) -> None:
    try:
        from playwright.sync_api import sync_playwright

        SESSION_ROOT.mkdir(parents=True, exist_ok=True)
        profile_dir = SESSION_ROOT / session.profile
        profile_dir.mkdir(parents=True, exist_ok=True)
        pw = sync_playwright().start()
        guard = ag55._url_allowed_result(
            session.start_url,
            local_preview=session.local_preview,
            loopback_ports=session.loopback_ports,
        )
        ignore_https = guard.get("scope") == "bellini_read_only"
        context = pw.chromium.launch_persistent_context(
            str(profile_dir),
            headless=True,
            viewport={"width": 1366, "height": 768},
            ignore_https_errors=ignore_https,
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(session.start_url, wait_until="domcontentloaded", timeout=30000)
        with session.lock:
            session.pw = pw
            session.context = context
            session.page = page
            session.status = "ready"
        while True:
            item = session.command_queue.get()
            if item is None:
                break
            kind, payload, result_queue = item
            try:
                result_queue.put(_execute_page_command(session, kind, payload or {}))
            except Exception as exc:
                with session.lock:
                    session.last_error = str(exc)[:800]
                result_queue.put({"ok": False, "error": str(exc)[:800]})
    except Exception as exc:
        with session.lock:
            session.status = "failed"
            session.last_error = str(exc)[:800]
    finally:
        with session.lock:
            context = session.context
            pw = session.pw
        try:
            if context:
                context.close()
            if pw:
                pw.stop()
        except Exception:
            pass


def _call_worker(session: BrowserSession, kind: str, payload: dict[str, Any] | None = None, timeout: int = 30) -> dict[str, Any]:
    result_queue: queue.Queue = queue.Queue(maxsize=1)
    session.command_queue.put((kind, payload or {}, result_queue))
    try:
        return result_queue.get(timeout=timeout)
    except queue.Empty:
        return {"ok": False, "error": "browser_command_timeout"}


def _execute_page_command(session: BrowserSession, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    page = session.page
    if not page:
        return {"ok": False, "error": "page_not_ready", "status": session.status, "last_error": session.last_error}
    if kind == "status":
        return {"ok": True, "current_url": page.url, "title": page.title()}
    if kind == "screenshot":
        return {"ok": True, "png": page.screenshot(full_page=False)}
    if kind == "navigate":
        url = str(payload.get("url") or "").strip()
        guard = ag55._url_allowed_result(
            url,
            local_preview=session.local_preview,
            loopback_ports=session.loopback_ports,
        )
        if not guard.get("ok"):
            return {"ok": False, "error": "url_not_allowed", "url_guard": guard}
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
    elif kind == "click":
        page.mouse.click(float(payload.get("x") or 0), float(payload.get("y") or 0))
    elif kind == "type":
        page.keyboard.type(str(payload.get("text") or ""), delay=20)
    elif kind == "press":
        page.keyboard.press(str(payload.get("key") or "Enter"))
    elif kind == "wait":
        page.wait_for_timeout(int(payload.get("ms") or 1000))
    else:
        return {"ok": False, "error": "unknown_action"}
    return {"ok": True, "status": session.status, "current_url": page.url, "title": page.title()}


def status(session_id: str = "", token: str = "") -> dict[str, Any]:
    if session_id:
        session = _get_session(session_id, token)
        if not session:
            return {"ok": False, "error": "session_not_found_or_unauthorized"}
        out = _public_session(session)
        with session.lock:
            out["last_error"] = session.last_error
        if session.page:
            live = _call_worker(session, "status", timeout=10)
            out["current_url"] = live.get("current_url", "")
            out["title"] = live.get("title", "")
            if not live.get("ok"):
                out["last_error"] = live.get("error", out.get("last_error", ""))
        else:
            out["current_url"] = ""
            out["title"] = ""
        return {"ok": True, "session": out}
    with _registry_lock:
        sessions = [_public_session(s) for s in _sessions.values() if time.time() <= s.expires_at]
    return {"ok": True, "sessions": sessions}


def screenshot_png(session_id: str, token: str) -> bytes | None:
    session = _get_session(session_id, token)
    if not session:
        return None
    with session.lock:
        if not session.page:
            return None
    result = _call_worker(session, "screenshot", timeout=20)
    if result.get("ok"):
        return result.get("png")
    with session.lock:
        session.last_error = str(result.get("error") or "")[:800]
    return None


def screenshot_data_url(session_id: str, token: str) -> str:
    data = screenshot_png(session_id, token)
    if not data:
        return ""
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def action(session_id: str, token: str, kind: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    session = _get_session(session_id, token)
    if not session:
        return {"ok": False, "error": "session_not_found_or_unauthorized"}
    payload = payload or {}
    with session.lock:
        if not session.page:
            return {"ok": False, "error": "page_not_ready", "status": session.status, "last_error": session.last_error}
    result = _call_worker(session, kind, payload, timeout=35)
    if not result.get("ok"):
        with session.lock:
            session.last_error = str(result.get("error") or "")[:800]
    return result


def stop_session(session_id: str, token: str = "") -> dict[str, Any]:
    with _registry_lock:
        session = _sessions.get(session_id)
        if not session or (token and session.token != token):
            return {"ok": False, "error": "session_not_found_or_unauthorized"}
        _sessions.pop(session_id, None)
    with session.lock:
        session.status = "stopped"
        session.command_queue.put(None)
    return {"ok": True, "session_id": session_id, "status": "stopped"}
