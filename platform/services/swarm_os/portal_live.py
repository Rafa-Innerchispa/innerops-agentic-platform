"""Read-only live snapshots for the InnerOS admin portal.

The portal exposes three local/owned signals to authenticated administrators:

* the self-hosted ntfy cache (``ralfia-owner-ops`` event stream);
* InnerOS Owner Push (pending approvals + active agent work);
* GitHub notifications and recently pushed repositories through the host's
  existing ``gh`` login.

Nothing in this module writes to those systems.  Secrets and tokens never
leave the host: only whitelisted, presentation-ready fields are returned.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timezone
from typing import Any
from urllib.request import Request, urlopen

NTFY_CACHE = os.environ.get(
    "INNEROS_NTFY_CACHE",
    "/home/rlopez/inneros/inneros_core/platform/var/ntfy/cache.db",
)
OWNER_PUSH_BASE = os.environ.get("INNEROS_OWNER_PUSH_URL", "http://127.0.0.1:8244").rstrip("/")
GITHUB_OWNER = os.environ.get("INNEROS_GITHUB_OWNER", "Rafa-Innerchispa")
try:
    GITHUB_CACHE_TTL = max(30.0, min(float(os.environ.get("INNEROS_GITHUB_CACHE_TTL", "120")), 3600.0))
except Exception:
    GITHUB_CACHE_TTL = 120.0

_GH_CACHE: dict[str, Any] = {"ts": 0.0, "data": None, "limit": 0}
_GH_LOCK = threading.Lock()


def _clean(value: Any, limit: int = 280) -> str:
    text = str(value or "")
    if any(marker in text for marker in ("Ã", "Â", "â€")):
        def _fix(match: re.Match) -> str:
            try:
                return match.group(0).encode("latin-1").decode("utf-8")
            except Exception:
                return match.group(0)

        text = re.sub(r"(?:Ã[\x80-\xBF]|Â[\x80-\xBF])", _fix, text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text)
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def _iso(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()
        except Exception:
            return ""
    text = str(value).strip()
    if text.replace(".", "", 1).isdigit():
        try:
            return datetime.fromtimestamp(float(text), tz=timezone.utc).isoformat()
        except Exception:
            return text
    return text


def _http_json(url: str, timeout: float = 2.0) -> Any:
    req = Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "InnerOS-Portal/1.0"},
    )
    with urlopen(req, timeout=timeout) as response:  # noqa: S310 - fixed localhost base
        raw = response.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def read_ntfy(limit: int = 14) -> dict[str, Any]:
    """Return the newest messages from the local ntfy cache (read-only)."""
    limit = max(1, min(int(limit), 50))
    if not os.path.exists(NTFY_CACHE):
        return {"ok": False, "error": "ntfy_cache_unavailable", "total": 0, "items": []}
    try:
        con = sqlite3.connect(f"file:{NTFY_CACHE}?mode=ro", uri=True, timeout=1.2)
        con.row_factory = sqlite3.Row
        try:
            total = int(con.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
            rows = con.execute(
                "SELECT time, topic, title, message, priority, tags, click "
                "FROM messages ORDER BY time DESC LIMIT ?",
                (limit,),
            ).fetchall()
        finally:
            con.close()
    except Exception:
        return {"ok": False, "error": "ntfy_cache_unreadable", "total": 0, "items": []}
    items = []
    for row in rows:
        message = _clean(row["message"], 320)
        title = _clean(row["title"], 140) or _clean(message, 80) or "(sin título)"
        click = str(row["click"] or "").strip()
        url = click if click.startswith(("https://", "http://")) else ""
        tags = [t.strip() for t in str(row["tags"] or "").split(",") if t.strip()][:6]
        items.append(
            {
                "time": _iso(row["time"]),
                "topic": _clean(row["topic"], 60),
                "title": title,
                "message": message,
                "priority": int(row["priority"] or 0),
                "tags": tags,
                "url": url,
            }
        )
    return {
        "ok": True,
        "topic": items[0]["topic"] if items else "ralfia-owner-ops",
        "total": total,
        "items": items,
    }


def _owner_push_rows(path: str, key: str, timeout: float = 2.0) -> list[dict[str, Any]]:
    payload = _http_json(f"{OWNER_PUSH_BASE}{path}", timeout=timeout)
    rows = payload.get(key) if isinstance(payload, dict) else None
    return rows if isinstance(rows, list) else []


def read_owner_push(limit: int = 8) -> dict[str, Any]:
    """Return pending approvals and active work from local Owner Push."""
    limit = max(1, min(int(limit), 25))
    try:
        pending = _owner_push_rows("/api/owner-ops/pending?limit=50", "pending")
        active = _owner_push_rows("/api/owner-ops/active?limit=50", "active")
    except Exception:
        return {
            "ok": False,
            "error": "owner_push_unreachable",
            "pending_count": 0,
            "active_count": 0,
            "pending": [],
            "active": [],
        }
    pending_items = []
    for row in pending[:limit]:
        pending_items.append(
            {
                "title": _clean(row.get("title") or row.get("objective") or row.get("message") or "Aprobación", 160),
                "objective": _clean(row.get("objective") or row.get("message"), 220),
                "status": _clean(row.get("status") or "pending", 40),
                "source": _clean(row.get("source") or "", 40),
                "created_at": _iso(row.get("created_at")),
            }
        )
    active_items = []
    for row in active[:limit]:
        active_items.append(
            {
                "title": _clean(row.get("title") or row.get("human_task_id") or "Trabajo activo", 160),
                "status": _clean(row.get("status") or "", 48),
                "assignee": _clean(row.get("assignee") or row.get("from_agent") or "", 40),
                "updated_at": _iso(row.get("updated_at") or row.get("created_at")),
            }
        )
    return {
        "ok": True,
        "pending_count": len(pending),
        "active_count": len(active),
        "pending": pending_items,
        "active": active_items,
    }


def events_snapshot(*, ntfy_limit: int = 14, task_limit: int = 8) -> dict[str, Any]:
    return {
        "ok": True,
        "generated_at": _iso(time.time()),
        "ntfy": read_ntfy(ntfy_limit),
        "owner_push": read_owner_push(task_limit),
    }


def _gh_bin() -> str:
    return shutil.which("gh") or "/snap/bin/gh"


def _gh_api(endpoint: str, timeout: float = 12.0) -> Any:
    env = os.environ.copy()
    env.setdefault("GH_PROMPT_DISABLED", "1")
    env.setdefault("NO_COLOR", "1")
    proc = subprocess.run(
        [_gh_bin(), "api", endpoint],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError("github_api_failed")
    return json.loads(proc.stdout)


def _notification_url(subject_url: str, repo: str) -> str:
    raw = str(subject_url or "").strip()
    if raw.startswith("https://api.github.com/repos/"):
        candidate = raw.replace("https://api.github.com/repos/", "https://github.com/", 1)
        if "/pulls/" in candidate:
            candidate = candidate.replace("/pulls/", "/pull/", 1)
        if any(part in candidate for part in ("/issues/", "/pull/", "/commits/", "/releases/")):
            return candidate
    return f"https://github.com/{repo}" if repo else "https://github.com/notifications"


def _github_fetch(limit: int) -> dict[str, Any]:
    notifications_raw = _gh_api("notifications?all=false&per_page=50")
    repos_raw = _gh_api(f"users/{GITHUB_OWNER}/repos?per_page=100&sort=pushed")
    if not isinstance(notifications_raw, list) or not isinstance(repos_raw, list):
        raise RuntimeError("github_api_unexpected_shape")
    notifications = []
    for row in notifications_raw[:limit]:
        repo = str(((row.get("repository") or {}).get("full_name")) or "")
        subject = row.get("subject") or {}
        notifications.append(
            {
                "repo": _clean(repo, 90),
                "type": _clean(subject.get("type") or "", 30),
                "title": _clean(subject.get("title") or "Notificación", 180),
                "reason": _clean(row.get("reason") or "", 40),
                "updated_at": _iso(row.get("updated_at")),
                "url": _notification_url(str(subject.get("url") or ""), repo),
            }
        )
    repos = []
    for row in repos_raw[:limit]:
        repos.append(
            {
                "name": _clean(row.get("name") or "", 90),
                "description": _clean(row.get("description") or "", 180),
                "url": str(row.get("html_url") or ""),
                "pushed_at": _iso(row.get("pushed_at") or row.get("updated_at")),
                "language": _clean(row.get("language") or "", 30),
                "stars": int(row.get("stargazers_count") or 0),
                "private": bool(row.get("private")),
            }
        )
    return {
        "ok": True,
        "unread_count": len(notifications_raw),
        "notifications": notifications,
        "repos": repos,
    }


def github_snapshot(limit: int = 8) -> dict[str, Any]:
    """Return GitHub unread notifications + recently pushed repos (cached)."""
    limit = max(1, min(int(limit), 20))
    now = time.time()
    with _GH_LOCK:
        cached = _GH_CACHE.get("data")
        if (
            cached
            and int(_GH_CACHE.get("limit") or 0) >= limit
            and now - float(_GH_CACHE.get("ts") or 0) < GITHUB_CACHE_TTL
        ):
            return cached
        try:
            data = _github_fetch(limit)
            _GH_CACHE.update({"ts": now, "data": data, "limit": limit})
            return data
        except Exception:
            if cached:
                stale = dict(cached)
                stale["stale"] = True
                return stale
            return {
                "ok": False,
                "error": "github_unavailable",
                "unread_count": 0,
                "notifications": [],
                "repos": [],
            }
