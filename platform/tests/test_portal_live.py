"""Read-only live snapshot tests for the InnerOS admin event center."""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PORTAL_DIR = ROOT / "services" / "swarm_os"
if str(PORTAL_DIR) not in sys.path:
    sys.path.insert(0, str(PORTAL_DIR))

import portal_live  # noqa: E402


def _ntfy_db(path: Path):
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE messages (id INTEGER PRIMARY KEY, mid TEXT, sequence_id INTEGER, time INTEGER, "
        "event TEXT, expires INTEGER, topic TEXT, message TEXT, title TEXT, priority INTEGER, tags TEXT, "
        "click TEXT, icon TEXT, actions TEXT, attachment_name TEXT, attachment_type TEXT, attachment_size INTEGER, "
        "attachment_expires INTEGER, attachment_url TEXT, attachment_deleted INTEGER, sender TEXT, user TEXT, "
        "content_type TEXT, encoding TEXT, published INTEGER)"
    )
    con.execute(
        "INSERT INTO messages (time, topic, title, message, priority, tags, click) VALUES (?,?,?,?,?,?,?)",
        (1798064818, "ralfia-owner-ops", "GitHub+GitLab", "Agente forja · GitHub auth: ok", 3, "warning,github", "https://github.com/notifications"),
    )
    con.commit()
    con.close()


def test_read_ntfy_returns_newest_messages_read_only():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "cache.db"
        _ntfy_db(db)
        with patch.object(portal_live, "NTFY_CACHE", str(db)):
            snap = portal_live.read_ntfy(5)
    assert snap["ok"] is True
    assert snap["total"] == 1
    item = snap["items"][0]
    assert item["title"] == "GitHub+GitLab"
    assert item["tags"] == ["warning", "github"]
    assert item["url"] == "https://github.com/notifications"
    assert item["time"].startswith("2026-12-23T")


def test_read_owner_push_shapes_pending_and_active():
    def fake(path, key, timeout=2.0):
        if key == "pending":
            return [{"title": "Aprobar factura", "status": "pending", "source": "inbox", "created_at": 1798064000}]
        return [{"title": "ThShips discovery", "status": "claimed", "assignee": "codex", "updated_at": "2026-12-23T20:00:00Z"}]

    with patch.object(portal_live, "_owner_push_rows", side_effect=fake):
        snap = portal_live.read_owner_push(5)
    assert snap["ok"] is True
    assert snap["pending_count"] == 1 and snap["active_count"] == 1
    assert snap["pending"][0]["title"] == "Aprobar factura"
    assert snap["active"][0]["assignee"] == "codex"


def test_events_snapshot_combines_sources():
    with patch.object(portal_live, "read_ntfy", return_value={"ok": True, "items": [], "total": 0}), patch.object(
        portal_live, "read_owner_push", return_value={"ok": True, "pending": [], "active": [], "pending_count": 0, "active_count": 0}
    ):
        snap = portal_live.events_snapshot()
    assert snap["ok"] is True
    assert snap["generated_at"]
    assert snap["ntfy"]["ok"] is True and snap["owner_push"]["ok"] is True


def test_github_snapshot_caches_and_handles_failures():
    portal_live._GH_CACHE.update({"ts": 0.0, "data": None})
    sample = {"ok": True, "unread_count": 1, "notifications": [{"title": "CI"}], "repos": []}
    with patch.object(portal_live, "_github_fetch", return_value=sample) as fetch:
        first = portal_live.github_snapshot(5)
        second = portal_live.github_snapshot(5)
    assert first["ok"] is True and second["ok"] is True
    assert fetch.call_count == 1
    portal_live._GH_CACHE.update({"ts": 0.0, "data": None})
    with patch.object(portal_live, "_github_fetch", side_effect=RuntimeError("github_api_failed")):
        failed = portal_live.github_snapshot(5)
    assert failed["ok"] is False
    assert failed["notifications"] == []
