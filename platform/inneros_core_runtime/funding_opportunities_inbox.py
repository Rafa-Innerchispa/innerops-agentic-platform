"""Unified hackathon / funding opportunity inbox for ChatGPT MCP (single query surface)."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any

from inneros_core_runtime import funding_registry
from inneros_core_runtime.settings import COL_FUNDING_OPPORTUNITY_INBOX
from raphiia_openai import mongo_store

_HACKATHON_MARKERS = (
    "hackathon",
    "devpost",
    "grant",
    "funding",
    "credits",
    "xprize",
    "prize",
    "competition",
    "convocatoria",
)
_INBOX_STATUSES = frozenset({"new", "reviewed", "pursuing", "dismissed", "expired"})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _oid_key(source: str, external_ref: str) -> str:
    raw = f"{source}|{external_ref}".encode()
    return "opp_" + hashlib.sha256(raw).hexdigest()[:16]


def _serialize(doc: dict[str, Any]) -> dict[str, Any]:
    out = dict(doc)
    if "_id" in out:
        out["_id"] = str(out["_id"])
    return out


def _local_tier_hint(title: str, description: str = "") -> str:
    """Heuristic for ChatGPT: IDE vs local Qwen vs orchestration only."""
    text = f"{title} {description}".lower()
    if any(m in text for m in ("video", "mp4", "render", "ui design", "figma", "full stack web")):
        return "B_ide_session"
    if any(m in text for m in ("sdk", "integration", "hardware", "firmware", "multi-file", "production")):
        return "B_ide_session"
    if any(m in text for m in ("script", "cli", "small tool", "documentation", "readme")):
        return "C_qwen_local"
    return "A_chatgpt_plan_then_dispatch"


def refresh_funding_opportunities_inbox(
    *,
    email_query: str = "hackathon credits grant devpost",
    email_limit: int = 25,
    program_limit: int = 40,
) -> dict[str, Any]:
    """Merge funding registry programs + email archive hits into one Mongo inbox."""
    from raphiia_openai.agents import ag53_hackathon_agent as ag53

    now = _now()
    db = mongo_store.get_db()
    col = db[COL_FUNDING_OPPORTUNITY_INBOX]
    upserted = 0
    sources: dict[str, int] = {"registry_program": 0, "email": 0}

    programs = funding_registry.list_funding_programs(limit=program_limit)
    for row in programs.get("items") or []:
        name = str(row.get("name") or "")
        desc = str(row.get("description") or "")
        blob = (name + " " + desc + " " + " ".join(row.get("tags") or [])).lower()
        if not any(m in blob for m in _HACKATHON_MARKERS):
            continue
        ext = str(row.get("_id") or name)
        opp_id = _oid_key("registry_program", ext)
        doc = {
            "opportunity_id": opp_id,
            "source": "registry_program",
            "external_ref": ext,
            "title": name,
            "summary": desc[:2000],
            "url": str((row.get("metadata") or {}).get("url") or ""),
            "tags": list(row.get("tags") or []),
            "status": str(row.get("status") or "active"),
            "inbox_status": "new",
            "local_tier_hint": _local_tier_hint(name, desc),
            "discovered_at": row.get("created_at") or now,
            "updated_at": now,
            "last_scan_at": now,
        }
        col.update_one({"opportunity_id": opp_id}, {"$set": doc, "$setOnInsert": {"owner_status": "new"}}, upsert=True)
        upserted += 1
        sources["registry_program"] += 1

    scan = ag53.agent_hackathon_scan_emails(query=email_query, limit=email_limit)
    for row in scan.get("opportunities") or []:
        subj = str(row.get("subject") or "sin asunto")
        ext = str(row.get("message_id") or subj)
        opp_id = _oid_key("email", ext)
        doc = {
            "opportunity_id": opp_id,
            "source": "email",
            "external_ref": ext,
            "title": subj,
            "summary": f"From: {row.get('from') or '?'} | {row.get('date') or ''}"[:2000],
            "url": "",
            "tags": ["email"],
            "status": "active",
            "inbox_status": "new",
            "local_tier_hint": _local_tier_hint(subj),
            "discovered_at": row.get("date") or now,
            "updated_at": now,
            "last_scan_at": now,
        }
        col.update_one({"opportunity_id": opp_id}, {"$set": doc, "$setOnInsert": {"owner_status": "new"}}, upsert=True)
        upserted += 1
        sources["email"] += 1

    total = col.count_documents({})
    return {
        "ok": True,
        "refreshed_at": now,
        "upserted_this_run": upserted,
        "sources": sources,
        "inbox_total": total,
        "email_scan_count": scan.get("count"),
    }


def list_funding_opportunities_inbox(
    *,
    query: str | None = None,
    inbox_status: str | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    db = mongo_store.get_db()
    limit = max(1, min(int(limit), 100))
    filt: dict[str, Any] = {}
    if inbox_status and inbox_status.strip().lower() in _INBOX_STATUSES:
        filt["inbox_status"] = inbox_status.strip().lower()
    if query and query.strip():
        q = re.escape(query.strip())
        filt["$or"] = [
            {"title": {"$regex": q, "$options": "i"}},
            {"summary": {"$regex": q, "$options": "i"}},
            {"tags": {"$elemMatch": {"$regex": q, "$options": "i"}}},
        ]
    rows = list(
        db[COL_FUNDING_OPPORTUNITY_INBOX]
        .find(filt, {"_id": 0})
        .sort("updated_at", -1)
        .limit(limit)
    )
    return {
        "ok": True,
        "count": len(rows),
        "items": rows,
        "filter": filt,
        "hint": "Use local_tier_hint: A=plan in ChatGPT; B=Antigravity/Cursor; C=Qwen AMD migajitas.",
    }


def set_opportunity_owner_status(opportunity_id: str, owner_status: str) -> dict[str, Any]:
    st = (owner_status or "").strip().lower()
    if st not in _INBOX_STATUSES:
        return {"ok": False, "error": "invalid_inbox_status", "allowed": sorted(_INBOX_STATUSES)}
    db = mongo_store.get_db()
    res = db[COL_FUNDING_OPPORTUNITY_INBOX].update_one(
        {"opportunity_id": opportunity_id.strip()},
        {"$set": {"inbox_status": st, "owner_status": st, "updated_at": _now()}},
    )
    return {"ok": res.matched_count > 0, "matched": res.matched_count, "opportunity_id": opportunity_id}