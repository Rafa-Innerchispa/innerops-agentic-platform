"""IDE + CLI fabric: Intel, AMD, Windows laptops — project activity + resume OPS."""

from __future__ import annotations

import os
import re
import socket
import uuid
from datetime import datetime, timezone
from typing import Any

from raphiia_openai import mongo_store

CAPABILITY_RESUME = "inneros.resume_ops_task.v1"
SESSION_COL = "inneros_ide_work_sessions"
ACTIVITY_COL = "inneros_project_activity_log"
OPS_COL = "ralfia_ops_tasks"

SUPPORTED_AGENTS = frozenset(
    {
        "antigravity",
        "cursor",
        "codex",
        "gemini",
        "meta",
        "muse",
        "chatgpt",
        "kiro",
        "qwen",
        "dev_swarm",
        "cli",
    }
)
_SECRETISH = re.compile(r"(api[_-]?key|password|secret|token|bearer|authorization)=", re.I)
NODE_ALIASES = {
    "intel": "intel",
    "1.4": "intel",
    "amd": "amd",
    "1.5": "amd",
    "windows": "windows",
    "win": "windows",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slug_agent(value: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return key or "unknown"


def infer_execution_node(host: str = "", node: str = "") -> str:
    raw = (node or host or "").strip().lower()
    for token, canonical in NODE_ALIASES.items():
        if token in raw:
            return canonical
    hn = (host or socket.gethostname()).lower()
    if "192.168.1.5" in hn or "amd" in hn or "gpu" in hn:
        return "amd"
    if "windows" in hn or "lenovo" in hn or "desktop" in hn:
        return "windows"
    return os.getenv("INNEROS_NODE_ROLE", "intel").strip().lower() or "intel"


def _notion_page_id(url: str) -> str:
    text = (url or "").strip()
    if not text:
        return ""
    if re.match(r"^[a-f0-9]{32}$", text.replace("-", "")):
        return text.replace("-", "")
    m = re.search(r"([a-f0-9]{32})", text.replace("-", ""))
    return m.group(1) if m else ""


def _safe_text(value: str, limit: int) -> str:
    text = (value or "").replace("\n", " ").strip()
    if _SECRETISH.search(text):
        return ""
    return text[:limit]


def register_ide_work_session(
    *,
    agent_id: str,
    project_id: str = "",
    task_id: str = "",
    repo: str = "",
    host: str = "",
    node: str = "",
    ide_surface: str = "ide",
    windows_host_id: str = "",
    session_ref: str = "",
    branch: str = "",
    worktree: str = "",
    objective: str = "",
    checkpoint: str = "",
    next_action: str = "",
    git_sha: str = "",
    credits_status: str = "",
) -> dict[str, Any]:
    """Register active work on Intel/AMD/Windows (IDE or CLI headless).

    ``task_id`` is optional: a direct IDE session (no ops_) is a first-class
    row so ChatGPT/MCP can see who is working without inventing a duplicate OPS.
    """
    agent = _slug_agent(agent_id)
    if agent == "muse-code" or agent.startswith("muse"):
        agent = "muse"
    if agent not in SUPPORTED_AGENTS and agent not in {"google-antigravity", "meta-ai"}:
        agent = _slug_agent(agent_id.split("-")[0])
    exec_node = infer_execution_node(host=host, node=node)
    win_id = (windows_host_id or os.getenv("INNEROS_WINDOWS_HOST_ID", "")).strip()
    session_id = session_ref.strip() or f"sess_{uuid.uuid4().hex[:16]}"
    now = _now()
    doc = {
        "session_id": session_id,
        "agent_id": agent,
        "project_id": (project_id or "").strip().lower() or None,
        "task_id": (task_id or "").strip() or None,
        "repo": (repo or "").strip() or None,
        "host": (host or socket.gethostname())[:200],
        "execution_node": exec_node,
        "ide_surface": (ide_surface or "ide").strip()[:40],
        "windows_host_id": win_id or None,
        "transport": "windows_bridge" if exec_node == "windows" else "direct_mcp",
        "branch": _safe_text(branch, 200) or None,
        "worktree": _safe_text(worktree, 400) or None,
        "objective": _safe_text(objective, 500) or None,
        "checkpoint": _safe_text(checkpoint, 400) or None,
        "next_action": _safe_text(next_action, 400) or None,
        "git_sha": _safe_text(git_sha, 64) or None,
        "credits_status": _safe_text(credits_status, 200) or None,
        "heartbeat_at": now,
        "updated_at": now,
        "status": "active",
        "ops_required": bool((task_id or "").strip()),
    }
    db = mongo_store.get_db()
    db[SESSION_COL].update_one({"session_id": session_id}, {"$set": doc, "$setOnInsert": {"created_at": _now()}}, upsert=True)
    if project_id or task_id:
        log_project_activity(
            event="ide_session_registered",
            agent_id=agent,
            project_id=project_id,
            task_id=task_id,
            summary=f"{agent}@{exec_node} ({ide_surface})",
            sync_notion=True,
        )
    return {"ok": True, "session": doc, "supported_agents": sorted(SUPPORTED_AGENTS)}


def log_project_activity(
    *,
    event: str,
    agent_id: str,
    project_id: str = "",
    task_id: str = "",
    summary: str,
    details: dict[str, Any] | None = None,
    sync_notion: bool = True,
) -> dict[str, Any]:
    entry = {
        "activity_id": f"act_{uuid.uuid4().hex[:14]}",
        "event": event[:80],
        "agent_id": _slug_agent(agent_id),
        "project_id": (project_id or "").strip().lower() or None,
        "task_id": (task_id or "").strip() or None,
        "summary": (summary or "")[:2000],
        "details": details or {},
        "created_at": _now(),
    }
    mongo_store.get_db()[ACTIVITY_COL].insert_one(entry)
    notion_result: dict[str, Any] | None = None
    if sync_notion and project_id:
        notion_result = _sync_activity_to_notion(project_id=project_id, entry=entry)
    return {"ok": True, "activity": {k: v for k, v in entry.items() if k != "details"}, "notion": notion_result}


def _sync_activity_to_notion(*, project_id: str, entry: dict[str, Any]) -> dict[str, Any]:
    from inneros_core_runtime import project_dossiers as pdoss

    dossier = pdoss.get_project_dossier(project_id)
    if not dossier.get("ok"):
        return {"ok": False, "skipped": "no_dossier"}
    page_url = str((dossier.get("dossier") or {}).get("notion_page_url") or "")
    page_id = _notion_page_id(page_url)
    if not page_id:
        return {"ok": False, "skipped": "no_notion_page_url"}
    line = (
        f"[{entry.get('created_at')}] {entry.get('agent_id')} · {entry.get('event')}: "
        f"{entry.get('summary')} (task={entry.get('task_id') or '—'})"
    )
    try:
        from inneros_core_runtime import notion_bridge

        return notion_bridge.add_notion_page_comment(page_id, line[:1800])
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}


def resume_ops_task(
    *,
    task_id: str,
    agent_id: str,
    local_first: bool = True,
    host: str = "",
    node: str = "",
    ide_surface: str = "ide",
    windows_host_id: str = "",
    auto_register_session: bool = True,
    context_budget_chars: int = 12000,
) -> dict[str, Any]:
    """One-liner backend: bootstrap + binding + claim instructions + session registry."""
    tid = (task_id or "").strip()
    agent = _slug_agent(agent_id)
    if not tid:
        return {"ok": False, "error": "task_id_required", "capability": CAPABILITY_RESUME}

    from inneros_core_runtime import agent_context_bootstrap as acb
    from inneros_core_runtime import ops_dispatch_policy as odp
    from inneros_core_runtime import execution_binding as eb

    task = mongo_store.get_db()[OPS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": tid}

    if local_first:
        payload = dict(task.get("payload") or {})
        payload["no_external_spend"] = True
        payload["allow_cloud_inference"] = False
        payload["local_inference_only"] = True
        task = odp.apply_dispatch_policy({**task, "payload": payload})

    pack = acb.bootstrap(
        agent_id=agent,
        task_id=tid,
        project_id=str(task.get("project_id") or task.get("related_project") or ""),
        repo=str(task.get("repo") or ""),
        context_budget_chars=context_budget_chars,
    )
    binding = eb.resolve_execution_binding(task)
    session = None
    if auto_register_session:
        session = register_ide_work_session(
            agent_id=agent,
            project_id=str(task.get("project_id") or task.get("related_project") or ""),
            task_id=tid,
            repo=str(task.get("repo") or ""),
            host=host,
            node=node,
            ide_surface=ide_surface,
            windows_host_id=windows_host_id,
        )

    claim_tool = {
        "antigravity": "antigravity_claim_ops_task",
        "cursor": "cursor_claim_ops_task",
        "codex": "codex_claim_ops_task",
        "gemini": "gemini_claim_ops_task",
        "meta": "inneros_resume_ops_task",
        "muse": "meta_claim_ops_task",
        "kiro": "kiro_claim_ops_task",
        "chatgpt": "create_ops_task",
    }.get(agent, f"{agent}_claim_ops_task")

    steps = [
        f"1. Contexto cargado (digest `{pack.get('package_digest')}`).",
        f"2. Ejecutar MCP `{claim_tool}` con task_id=`{tid}` (y owner_approved si aplica).",
        "3. Trabajar con `package_markdown` / worktree indicado — no repasar chat.",
        "4. Cerrar fase: `agent_context_checkpoint` + evidencia en `complete_ops_task`.",
    ]
    if local_first or odp.task_forbids_paid_cloud(task):
        steps.insert(1, "Local-first: no usar bounded headless Antigravity en coding.")

    log_project_activity(
        event="resume_ops_task",
        agent_id=agent,
        project_id=str(task.get("project_id") or task.get("related_project") or ""),
        task_id=tid,
        summary=f"Resume solicitado local_first={local_first}",
        details={"digest": pack.get("package_digest"), "node": infer_execution_node(host, node)},
        sync_notion=True,
    )

    inbox_ack: dict[str, Any] = {"ok": False, "acked": [], "skipped": "not_attempted"}
    try:
        from inneros_core_runtime.memory import agent_messages as am

        inbox_ack = am.ack_dispatch_messages_for_task(tid, agent)
        inbox_ack["session_id"] = ((session or {}).get("session") or {}).get("session_id")
        inbox_ack["repo"] = str(task.get("repo") or "")
    except Exception as exc:
        inbox_ack = {"ok": False, "acked": [], "error": str(exc)[:200]}

    return {
        "ok": True,
        "capability": CAPABILITY_RESUME,
        "task_id": tid,
        "agent_id": agent,
        "execution_binding": binding,
        "owner_execution_summary": eb.owner_execution_summary(task, binding),
        "bootstrap": pack,
        "session": (session or {}).get("session"),
        "inbox_ack": inbox_ack,
        "ordered_steps": steps,
        "owner_pocket_line": f"InnerOS resume {tid} → {agent}@{infer_execution_node(host, node)}",
    }


def fabric_status() -> dict[str, Any]:
    db = mongo_store.get_db()
    active = db[SESSION_COL].count_documents({"status": "active"})
    recent = list(db[SESSION_COL].find({}, {"_id": 0}).sort("updated_at", -1).limit(8))
    windows: dict[str, Any] = {"ok": False}
    try:
        from inneros_core_runtime import capability_gateway_windows as cgw

        windows = cgw.windows_bridge_health()
    except Exception as exc:
        windows = {"ok": False, "error": type(exc).__name__}
    return {
        "ok": True,
        "active_sessions": active,
        "recent_sessions": recent,
        "supported_agents": sorted(SUPPORTED_AGENTS),
        "nodes": ["intel", "amd", "windows"],
        "windows_bridge": windows,
        "collections": {
            "sessions": SESSION_COL,
            "activity": ACTIVITY_COL,
        },
    }