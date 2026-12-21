"""Owner PWA: búsqueda y ficha completa por OPS (agrupada, sin ruido ntfy)."""

from __future__ import annotations

import re
from typing import Any

from raphiia_openai import mongo_store

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime import ops_task_retry as otr

_MSG_COL = "ralfia_agent_messages"
_INBOX_COL = "ralfia_owner_push_inbox"


def _normalize_query(q: str) -> str:
    return (q or "").strip().lower()


def search_ops_tasks(q: str, *, limit: int = 20) -> dict[str, Any]:
    needle = _normalize_query(q)
    if len(needle) < 3:
        return {"ok": False, "error": "query_too_short", "min_length": 3}
    lim = max(1, min(int(limit or 20), 40))
    col = mongo_store.get_db()[OPS_TASKS_COL]
    clauses: list[dict[str, Any]] = []
    if needle.startswith("ops_") or needle.startswith("msg_"):
        clauses.append({"task_id": {"$regex": re.escape(needle), "$options": "i"}})
        clauses.append({"source_message_id": {"$regex": re.escape(needle), "$options": "i"}})
    else:
        pat = re.escape(needle)
        clauses.extend(
            [
                {"task_id": {"$regex": pat, "$options": "i"}},
                {"human_task_id": {"$regex": pat, "$options": "i"}},
                {"correlation_id": {"$regex": pat, "$options": "i"}},
                {"title": {"$regex": pat, "$options": "i"}},
                {"source_message_id": {"$regex": pat, "$options": "i"}},
            ]
        )
    rows = list(
        col.find({"$or": clauses}, {"_id": 0})
        .sort("updated_at", -1)
        .limit(lim)
    )
    from inneros_core_runtime import human_task_id as hti

    items = []
    for t in rows:
        refs = hti.owner_reference_bundle(t)
        items.append(
            {
                "task_id": t.get("task_id"),
                "status": t.get("status"),
                "title": t.get("title"),
                "assignee": t.get("assignee"),
                "correlation_id": t.get("correlation_id"),
                "human_task_id": t.get("human_task_id"),
                "updated_at": t.get("updated_at"),
                "owner_pocket_line": refs.get("pocket_line"),
                "owner_reference_line": refs.get("line"),
                "retryable": otr.ops_task_failure_digest(str(t.get("task_id") or "")).get("retryable"),
            }
        )
    return {"ok": True, "query": q, "count": len(items), "tasks": items}


def list_recent_ops_tasks(*, limit: int = 35, pending_auth_only: bool = False) -> dict[str, Any]:
    """Lista OPS recientes para PWA (sin mezclar ntfy)."""
    from inneros_core_runtime import human_task_id as hti

    lim = max(1, min(int(limit or 35), 60))
    col = mongo_store.get_db()[OPS_TASKS_COL]
    rows = list(col.find({}, {"_id": 0}).sort("updated_at", -1).limit(lim * 2))
    items: list[dict[str, Any]] = []
    for t in rows:
        if pending_auth_only:
            if t.get("owner_authorized_at"):
                continue
            st = str(t.get("status") or "").lower()
            if st in {"completed", "cancelled", "canceled", "failed", "superseded"}:
                continue
        refs = hti.owner_reference_bundle(t)
        items.append(
            {
                "task_id": t.get("task_id"),
                "status": t.get("status"),
                "title": t.get("title"),
                "assignee": t.get("assignee"),
                "preferred_provider": t.get("preferred_provider"),
                "correlation_id": t.get("correlation_id"),
                "human_task_id": t.get("human_task_id"),
                "source_message_id": t.get("source_message_id"),
                "updated_at": t.get("updated_at"),
                "created_at": t.get("created_at"),
                "owner_authorized_at": t.get("owner_authorized_at"),
                "owner_pocket_line": refs.get("pocket_line"),
                "owner_reference_line": refs.get("line"),
                "needs_authorization": bool(not t.get("owner_authorized_at"))
                and str(t.get("status") or "").lower()
                not in {"completed", "failed", "cancelled", "canceled", "superseded"},
            }
        )
        if len(items) >= lim:
            break
    return {"ok": True, "tasks": items, "count": len(items)}


def _timeline_for_task(task_id: str) -> list[dict[str, Any]]:
    tid = (task_id or "").strip()
    db = mongo_store.get_db()
    events: list[dict[str, Any]] = []
    for doc in db[_MSG_COL].find({"task_id": tid}, {"_id": 0}).sort("created_at", -1).limit(40):
        events.append(
            {
                "kind": "agent_message",
                "at": doc.get("created_at"),
                "from": doc.get("from_agent") or doc.get("sender"),
                "to": doc.get("target_agent") or doc.get("recipient"),
                "title": doc.get("title") or doc.get("subject"),
                "excerpt": str(doc.get("content") or doc.get("body") or "")[:500],
                "message_id": doc.get("message_id"),
            }
        )
    for doc in db[_INBOX_COL].find({"task_id": tid}, {"_id": 0}).sort("created_at", -1).limit(20):
        events.append(
            {
                "kind": "push_inbox",
                "at": doc.get("created_at"),
                "status": doc.get("status"),
                "title": doc.get("title"),
                "provider": doc.get("provider"),
            }
        )
    events.sort(key=lambda x: str(x.get("at") or ""), reverse=True)
    return events[:50]


def ops_task_bundle(task_id: str) -> dict[str, Any]:
    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": tid}
    digest = otr.ops_task_failure_digest(tid)
    from inneros_core_runtime import human_task_id as hti

    refs = hti.owner_reference_bundle(task)
    # Retries en la cadena
    retry_children = list(
        mongo_store.get_db()[OPS_TASKS_COL].find(
            {"supersedes_task_id": tid}, {"_id": 0, "task_id": 1, "status": 1, "created_at": 1}
        ).sort("created_at", -1).limit(5)
    )
    prior = None
    if task.get("supersedes_task_id"):
        prior = mongo_store.get_db()[OPS_TASKS_COL].find_one(
            {"task_id": task["supersedes_task_id"]},
            {"_id": 0, "task_id": 1, "status": 1},
        )
    objective = str(task.get("objective") or "")
    return {
        "ok": True,
        "task_id": tid,
        **refs,
        "task": {
            "task_id": tid,
            "status": task.get("status"),
            "title": task.get("title"),
            "objective": objective[:8000],
            "objective_truncated": len(objective) > 8000,
            "assignee": task.get("assignee"),
            "preferred_provider": task.get("preferred_provider"),
            "preferred_model": task.get("preferred_model"),
            "execution_node": task.get("execution_node") or task.get("owner_execution_node"),
            "repo": task.get("repo"),
            "work_branch": task.get("work_branch"),
            "correlation_id": task.get("correlation_id"),
            "human_task_id": task.get("human_task_id"),
            "source_message_id": task.get("source_message_id"),
            "created_at": task.get("created_at"),
            "updated_at": task.get("updated_at"),
            "owner_authorized_at": task.get("owner_authorized_at"),
            "admission_normalized": task.get("admission_normalized"),
            "superseded_by": task.get("superseded_by"),
            "supersedes_task_id": task.get("supersedes_task_id"),
        },
        "digest": digest,
        "retryable": digest.get("retryable"),
        "timeline": _timeline_for_task(tid),
        "retry_children": retry_children,
        "prior_in_chain": prior,
    }