"""Project dossiers: compact handoff memory for ChatGPT → IDE without repasting chats.

Stored in Mongo on the InnerOS coordination node (Intel). Not a secret store.
"""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from typing import Any

from raphiia_openai import mongo_store

COL = "inneros_project_dossiers"
OWNER = "RAFAEL"
_PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,99}$", re.I)
OPS_COL = "ralfia_ops_tasks"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slug(project_id: str) -> str:
    raw = (project_id or "").strip()
    if "/" in raw and not raw.startswith("http"):
        raw = raw.split("/", 1)[-1]
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "-", raw).strip("-").lower()[:100]
    if not slug or not _PROJECT_ID_RE.match(slug):
        raise ValueError("invalid_project_id")
    return slug


def _coordination_topology() -> dict[str, Any]:
    """Where coordination runs today vs optional Vultr public mirror."""
    vultr_url = os.getenv("INNEROS_VULTR_MCP_URL", "").strip()
    intel_mcp = os.getenv("INNEROS_INTEL_MCP_URL", "http://192.168.1.4:8102").strip()
    return {
        "coordination_primary": "intel_local_mongodb",
        "mcp_home_url": intel_mcp,
        "public_mcp_mirror": vultr_url or None,
        "public_mirror_mode": "optional_vultr_replica" if vultr_url else "local_only",
        "secrets_store": "owner_vault_encrypted_mongo_intel",
        "hint": (
            "Datos de proyecto y OPS viven en Mongo en Intel. "
            "Secretos en owner_vault (cifrado). Vultr solo cuando INNEROS_VULTR_MCP_URL esté definido."
        ),
    }


def upsert_project_dossier(
    project_id: str,
    *,
    display_name: str = "",
    summary: str = "",
    rolling_context: str = "",
    active_blockers: list[str] | str | None = None,
    active_git_branches: list[dict[str, Any]] | None = None,
    repos: list[str] | str | None = None,
    notion_page_url: str = "",
    preferred_execution_tier: str = "",
    local_agent_notes: str = "",
    external_agent_notes: str = "",
    actor: str = OWNER,
) -> dict[str, Any]:
    pid = _slug(project_id)
    blockers = (
        [active_blockers]
        if isinstance(active_blockers, str)
        else [str(x).strip() for x in (active_blockers or []) if str(x).strip()]
    )
    repo_list = (
        [repos]
        if isinstance(repos, str)
        else [str(x).strip() for x in (repos or []) if str(x).strip()]
    )
    doc = {
        "project_id": pid,
        "display_name": (display_name or pid)[:200],
        "summary": (summary or "")[:12000],
        "rolling_context": (rolling_context or "")[:24000],
        "active_blockers": blockers[:40],
        "repos": repo_list[:20],
        "notion_page_url": (notion_page_url or "")[:500],
        "preferred_execution_tier": (preferred_execution_tier or "")[:40],
        "local_agent_notes": (local_agent_notes or "")[:8000],
        "external_agent_notes": (external_agent_notes or "")[:8000],
        "coordination_topology": _coordination_topology(),
        "updated_at": _now(),
        "updated_by": (actor or OWNER).upper(),
    }
    if active_git_branches is not None:
        doc["active_git_branches"] = active_git_branches[:40]
    db = mongo_store.get_db()
    db[COL].update_one(
        {"project_id": pid},
        {"$set": doc, "$setOnInsert": {"created_at": _now(), "owner_id": OWNER}},
        upsert=True,
    )
    saved = db[COL].find_one({"project_id": pid}, {"_id": 0})
    return {"ok": True, "project_id": pid, "dossier": saved}


def get_project_dossier(project_id: str) -> dict[str, Any]:
    pid = _slug(project_id)
    doc = mongo_store.get_db()[COL].find_one({"project_id": pid}, {"_id": 0})
    if not doc:
        return {"ok": False, "error": "dossier_not_found", "project_id": pid}
    return {"ok": True, "dossier": doc}


def get_project_handoff(
    project_id: str,
    *,
    ops_limit: int = 8,
    max_chars: int = 12000,
) -> dict[str, Any]:
    """Token-efficient pack for a new Antigravity/Cursor/Codex session."""
    base = get_project_dossier(project_id)
    if not base.get("ok"):
        return base
    dossier = dict(base["dossier"])
    pid = dossier["project_id"]
    db = mongo_store.get_db()
    ops_query: dict[str, Any] = {
        "$or": [
            {"project_id": pid},
            {"related_project": pid},
            {"human_task_id": {"$regex": pid, "$options": "i"}},
        ]
    }
    recent_ops = list(
        db[OPS_COL]
        .find(ops_query, {"_id": 0, "task_id": 1, "human_task_id": 1, "status": 1, "title": 1, "assignee": 1})
        .sort("updated_at", -1)
        .limit(max(1, min(ops_limit, 20)))
    )
    handoff_text_parts = [
        f"# Proyecto: {dossier.get('display_name') or pid}",
        f"project_id: {pid}",
        "",
        "## Resumen",
        str(dossier.get("summary") or "").strip() or "(sin resumen — completar con upsert_project_dossier)",
        "",
        "## Contexto reciente",
        str(dossier.get("rolling_context") or "").strip() or "(vacío)",
    ]
    if dossier.get("active_blockers"):
        handoff_text_parts.extend(["", "## Bloqueos activos", *[f"- {b}" for b in dossier["active_blockers"]]])
    if dossier.get("repos"):
        handoff_text_parts.extend(["", "## Repos", *[f"- {r}" for r in dossier["repos"]]])
    branches = dossier.get("active_git_branches") or []
    if branches:
        handoff_text_parts.extend(["", "## Ramas en trabajo (no perder)"])
        for row in branches[:15]:
            if isinstance(row, dict):
                handoff_text_parts.append(
                    f"- `{row.get('branch')}` @ {row.get('repo') or '?'} "
                    f"({row.get('status') or 'open'}) task={row.get('task_id') or '—'}"
                )
    if dossier.get("notion_page_url"):
        handoff_text_parts.append(f"\nNotion: {dossier['notion_page_url']}")
    if dossier.get("preferred_execution_tier"):
        handoff_text_parts.append(f"Tier sugerido: {dossier['preferred_execution_tier']}")
    if dossier.get("local_agent_notes"):
        handoff_text_parts.extend(["", "## Notas agentes locales (Qwen/Dev Swarm)", dossier["local_agent_notes"]])
    if dossier.get("external_agent_notes"):
        handoff_text_parts.extend(["", "## Notas IDEs (Antigravity/Cursor/Codex)", dossier["external_agent_notes"]])
    if recent_ops:
        handoff_text_parts.extend(["", "## OPS recientes"])
        for row in recent_ops:
            handoff_text_parts.append(
                f"- {row.get('task_id')} [{row.get('status')}] "
                f"{row.get('human_task_id') or ''} → {row.get('assignee')}: {(row.get('title') or '')[:120]}"
            )
    topo = dossier.get("coordination_topology") or _coordination_topology()
    handoff_text_parts.extend(
        [
            "",
            "## Coordinación",
            f"- Casa (Mongo/OPS): {topo.get('coordination_primary')}",
            f"- MCP: {topo.get('mcp_home_url')}",
            f"- Espejo público: {topo.get('public_mirror_mode')}",
            f"- Secretos: {topo.get('secrets_store')} (owner_vault_list_secrets sin valores)",
        ]
    )
    handoff_text = "\n".join(handoff_text_parts).strip()
    if len(handoff_text) > max_chars:
        handoff_text = handoff_text[: max_chars - 80] + "\n\n…(truncado; usa get_project_dossier para detalle)"
    digest = hashlib.sha256(handoff_text.encode("utf-8")).hexdigest()[:16]
    return {
        "ok": True,
        "project_id": pid,
        "handoff_digest": digest,
        "handoff_markdown": handoff_text,
        "recent_ops": recent_ops,
        "coordination_topology": topo,
        "secrets_hint": "Guardar con owner_vault_store_secret; listar con owner_vault_list_secrets (sin plaintext).",
    }


def register_project_branch(
    project_id: str,
    *,
    branch: str,
    repo: str = "",
    task_id: str = "",
    status: str = "active",
    pr_url: str = "",
    actor: str = OWNER,
) -> dict[str, Any]:
    """Track in-flight git branches so new chats do not lose work on orphan branches."""
    pid = _slug(project_id)
    br = (branch or "").strip()
    if not br:
        return {"ok": False, "error": "branch_required"}
    entry = {
        "branch": br[:200],
        "repo": (repo or "").strip()[:200],
        "task_id": (task_id or "").strip()[:80],
        "status": (status or "active").strip()[:40],
        "pr_url": (pr_url or "").strip()[:500],
        "updated_at": _now(),
        "updated_by": (actor or OWNER).upper(),
    }
    db = mongo_store.get_db()
    doc = db[COL].find_one({"project_id": pid}, {"_id": 0, "active_git_branches": 1})
    rows = list(doc.get("active_git_branches") or []) if doc else []
    rows = [r for r in rows if not (isinstance(r, dict) and r.get("branch") == br and r.get("repo") == entry["repo"])]
    rows.insert(0, entry)
    db[COL].update_one(
        {"project_id": pid},
        {
            "$set": {"active_git_branches": rows[:40], "updated_at": _now()},
            "$setOnInsert": {"created_at": _now(), "owner_id": OWNER, "display_name": pid},
        },
        upsert=True,
    )
    return {"ok": True, "project_id": pid, "branch": entry}


def enrich_ops_task_with_handoff(doc: dict[str, Any]) -> dict[str, Any]:
    """Attach compact dossier reference at OPS create time."""
    pid = str(doc.get("project_id") or doc.get("related_project") or "").strip()
    if not pid:
        return doc
    try:
        handoff = get_project_handoff(pid, ops_limit=5, max_chars=6000)
    except (ValueError, Exception):
        return doc
    if not handoff.get("ok"):
        return doc
    out = dict(doc)
    payload = dict(out.get("payload") or {})
    payload["project_handoff_digest"] = handoff.get("handoff_digest")
    payload["project_handoff_markdown"] = handoff.get("handoff_markdown")
    payload.setdefault("project_id", handoff.get("project_id"))
    out["payload"] = payload
    if not out.get("related_project"):
        out["related_project"] = handoff.get("project_id")
    return out