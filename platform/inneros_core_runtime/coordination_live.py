"""Estado vivo de coordinación — proyección de observabilidad e inventario operativo.

Arquitectura Canónica Congelada:
- Temporal es la única autoridad del lifecycle de tareas.
- Mongo es proyección de lectura, búsqueda, evidencia, histórico e inventario.
- NATS JetStream es el bus durable de eventos y mensajes.
- Coordination Live proyecta el estado operativo real sin ocultar anomalías ni estados terminales relevantes.
"""

from __future__ import annotations

import re
import secrets
import hashlib
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any
from pymongo import MongoClient

from raphiia_openai import mongo_store
from raphiia_openai.settings import COL_AGENT_MESSAGES, COORD_ROOT

STATE_KEY = "coordination_live"
OPS_TASKS_COL = "ralfia_ops_tasks"
RUNS_COL = "ralfia_external_repair_runs"
ESTADO_VIVO_PATH = COORD_ROOT / "HUB" / "ESTADO_VIVO.md"

MANDATORY_READS: tuple[str, ...] = (
    "00_LEER_PRIMERO.md",
    "HUB/ESTADO_VIVO.md",
    "HUB/RUNBOOK_COTIZACION_WHATSAPP.md",
    "PROTOCOLO_COMUNICACION_IAS_2026-07-11.md",
    "ESTADO_ACTUAL.md",
    "OPEN_QUESTIONS.md",
)

ASSIGNEES = frozenset({"cursor", "codex", "antigravity", "chatgpt", "gemini", "notion", "ralfia", "rafael"})
COMMIT_SHA_RE = re.compile(r"\b[0-9a-f]{40}\b", re.IGNORECASE)
SHA_EVIDENCE_KEYS = ("remote_commit_sha", "commit_sha", "commit", "sha", "merge_sha", "pr_merge_sha")


def _status_event_type(status: str) -> str:
    normalized = (status or "").strip().lower()
    return {
        "proposed": "task.created",
        "queued": "task.queued",
        "dispatched": "task.dispatched",
        "worker_starting": "task.worker_starting",
        "claimed": "task.claimed",
        "accepted": "task.claimed",
        "running": "task.running",
        "in_progress": "task.running",
        "verification": "task.verification",
        "blocked": "task.blocked",
        "completed": "task.completed",
        "failed": "task.failed",
        "cancelled": "task.cancelled",
        "superseded": "task.superseded",
    }.get(normalized, "task.heartbeat")


def _publish_task_event(
    event_type: str,
    task: dict[str, Any],
    *,
    actor: str,
    status: str = "",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    try:
        from inneros_core_runtime import durable_coordination_spine

        return durable_coordination_spine.publish_event(
            event_type,
            actor=(actor or "system").strip().lower(),
            task_id=str(task.get("task_id") or ""),
            correlation_id=str(task.get("correlation_id") or ""),
            repo=str(task.get("repo") or task.get("related_project") or ""),
            provider=str(task.get("preferred_provider") or task.get("provider_transport") or ""),
            model=str(task.get("preferred_model") or ""),
            status=status or str(task.get("status") or ""),
            payload=payload or {},
        )
    except Exception as exc:
        try:
            mongo_store.log_sync(
                "durable_coordination_event_failed",
                task_id=task.get("task_id"),
                correlation_id=task.get("correlation_id"),
                event_type=event_type,
                error=str(exc)[:500],
            )
        except Exception:
            pass
        return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_display() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _task_id() -> str:
    return f"ops_{secrets.token_hex(6)}"


def _normalize_repo_ref(repo: str | None) -> str | None:
    """Accept owner/name or https://github.com/owner/name(.git) for execution plane."""
    from inneros_core_runtime import ops_create_binding_validate as ocbv

    return ocbv.canonicalize_repo_ref(repo)


def bump_revision(*, reason: str, source: str = "system", current_priority: dict[str, Any] | None = None) -> dict[str, Any]:
    now = _now()
    now_d = _now_display()
    state = mongo_store.get_coordination_state(STATE_KEY)
    st = (state.get("state") or {}) if state.get("ok") else {}
    rev = int(st.get("revision") or 0) + 1
    new_state = {
        **st,
        "revision": rev,
        "updated_at": now,
        "updated_at_display": now_d,
        "reason": reason,
        "last_bump_source": source,
        "agent_acks": {},
    }
    if current_priority is not None:
        new_state["current_priority"] = current_priority
    mongo_store.upsert_coordination_state(key=STATE_KEY, data=new_state)
    return {"ok": True, "revision": rev, "updated_at": now, "reason": reason}


def _unread_messages() -> dict[str, int]:
    try:
        db = mongo_store.get_db()
        pipeline = [
            {"$match": {"status": {"$in": ["open", "unread", "pending", "delivered"]}}},
            {"$group": {"_id": {"$ifNull": ["$recipient", "$to"]}, "count": {"$sum": 1}}},
        ]
        results = list(db[COL_AGENT_MESSAGES].aggregate(pipeline))
        return {r["_id"]: r["count"] for r in results if r["_id"]}
    except Exception:
        return {}


def get_coordination_live() -> dict[str, Any]:
    """Proyección viva de observabilidad de InnerOS según la matriz canónica congelada."""
    state = mongo_store.get_coordination_state(STATE_KEY)
    st = (state.get("state") or {}) if state.get("ok") else {}
    rev = int(st.get("revision") or 0)
    unread = _unread_messages()
    acks = st.get("agent_acks") or {}

    db = mongo_store.get_db()
    all_tasks = list(db[OPS_TASKS_COL].find({}, {"_id": 0}))
    all_runs = list(db[RUNS_COL].find({}, {"_id": 0}))
    all_msgs = list(db[COL_AGENT_MESSAGES].find({}, {"_id": 0}))

    active_tasks = []
    waiting_or_blocked = []
    in_verification = []
    failed_tasks = []
    completed_recently = []
    completed_with_unread_handoff = []
    tasks_missing_required_evidence = []
    duplicate_execution_anomalies = []
    stale_workers = []

    now_dt = datetime.now(timezone.utc)
    recent_cutoff = (now_dt - timedelta(hours=24)).isoformat()

    # Map tasks
    task_map = {t.get("task_id"): t for t in all_tasks if t.get("task_id")}

    # Map unread messages by task_id
    unread_by_task = {}
    for m in all_msgs:
        if m.get("status") in ["open", "unread", "pending", "delivered"]:
            tid = m.get("task_id")
            if tid:
                unread_by_task.setdefault(tid, []).append(m)

    # Categorize tasks
    for t in all_tasks:
        tid = t.get("task_id", "")
        status = (t.get("status") or "").lower()
        updated_at = t.get("updated_at") or t.get("created_at") or ""

        if status in ["running", "in_progress", "claimed", "dispatched", "worker_starting"]:
            active_tasks.append(t)
            # Check stale heartbeat (> 300s)
            last_hb = t.get("last_heartbeat_at") or t.get("started_at")
            if last_hb:
                try:
                    hb_dt = datetime.fromisoformat(last_hb.replace("Z", "+00:00"))
                    if (now_dt - hb_dt).total_seconds() > 300:
                        stale_workers.append({"task_id": tid, "last_heartbeat": last_hb, "stale_seconds": (now_dt - hb_dt).total_seconds()})
                except Exception:
                    pass
        elif status in ["blocked", "waiting", "queued", "pending_human_review"]:
            waiting_or_blocked.append(t)
        elif status in ["verification"]:
            in_verification.append(t)
        elif status in ["failed", "verification_failed"]:
            failed_tasks.append(t)
        elif status in ["completed"]:
            if updated_at >= recent_cutoff:
                completed_recently.append(t)
            if tid in unread_by_task:
                completed_with_unread_handoff.append({
                    "task_id": tid,
                    "title": t.get("title"),
                    "completed_at": updated_at,
                    "unread_messages_count": len(unread_by_task[tid]),
                    "unread_recipients": [m.get("recipient") or m.get("to") for m in unread_by_task[tid]]
                })
            # Check required evidence
            req_ev = t.get("evidence_required") or []
            if req_ev and not t.get("evidence"):
                tasks_missing_required_evidence.append(tid)

    # Detect duplicate runs / anomalies
    runs_by_task = {}
    for r in all_runs:
        tid = r.get("task_id")
        if tid:
            runs_by_task.setdefault(tid, []).append(r)

    orphaned_runs = []
    for tid, rlist in runs_by_task.items():
        running_runs = [r for r in rlist if r.get("status") == "running"]
        completed_runs = [r for r in rlist if r.get("status") == "completed"]
        
        # Anomaly: both running and completed runs, or > 1 running runs
        if len(running_runs) > 1 or (running_runs and completed_runs):
            duplicate_execution_anomalies.append({
                "task_id": tid,
                "running_runs_count": len(running_runs),
                "completed_runs_count": len(completed_runs),
                "run_ids": [r.get("run_id") for r in rlist]
            })
        
        # Orphaned: running run for a completed or non-existent parent task
        parent = task_map.get(tid)
        if parent and parent.get("status") in ["completed", "failed", "cancelled"]:
            for rr in running_runs:
                orphaned_runs.append({"run_id": rr.get("run_id"), "task_id": tid, "parent_status": parent.get("status")})

    # Unacknowledged handoffs
    unacknowledged_handoffs = [
        {
            "message_id": m.get("message_id") or m.get("_id"),
            "task_id": m.get("task_id"),
            "sender": m.get("sender") or m.get("from"),
            "recipient": m.get("recipient") or m.get("to"),
            "subject": m.get("subject"),
            "status": m.get("status"),
            "created_at": m.get("created_at")
        }
        for m in all_msgs if m.get("status") in ["open", "unread", "pending", "delivered"]
    ]

    cluster_deg: dict = {}
    try:
        from inneros_core_runtime import ops_peer_degradation as opd

        row = mongo_store.get_coordination_state(opd.COORD_KEY)
        cluster_deg = (row.get("state") or {}) if row.get("ok") else {}
        if not cluster_deg.get("mode"):
            cluster_deg = opd.degradation_snapshot()
    except Exception as exc:
        cluster_deg = {"error": str(exc)[:160]}

    projections = {
            "active_tasks": active_tasks,
            "waiting_or_blocked": waiting_or_blocked,
            "in_verification": in_verification,
            "failed_tasks": failed_tasks,
            "completed_recently": completed_recently,
            "completed_with_unread_handoff": completed_with_unread_handoff,
            "orphaned_runs": orphaned_runs,
            "duplicate_execution_anomalies": duplicate_execution_anomalies,
            "tasks_missing_required_evidence": tasks_missing_required_evidence,
            "stale_workers": stale_workers,
            "unacknowledged_handoffs": unacknowledged_handoffs,
        }
    try:
        from inneros_core_runtime import universal_memory as um

        um_summary = um.build_live_summary(
            projections=projections,
            cluster_degradation=cluster_deg,
            revision=rev,
        )
    except Exception as exc:
        um_summary = {"ok": False, "error": str(exc)[:160]}

    return {
        "ok": True,
        "revision": rev,
        "updated_at": st.get("updated_at"),
        "updated_at_display": st.get("updated_at_display"),
        "reason": st.get("reason"),
        "mandatory_reads": list(MANDATORY_READS),
        "estado_vivo_path": "HUB/ESTADO_VIVO.md",
        "unread_messages": unread,
        "open_ops_count": len(active_tasks) + len(waiting_or_blocked) + len(in_verification),
        "agent_acks": acks,
        "current_priority": st.get("current_priority"),
        "cluster_degradation": cluster_deg,
        "universal_memory": um_summary,
        "projections": projections,
    }


def _recent_feed_lines(limit: int = 8) -> list[str]:
    feed = COORD_ROOT / "HUB" / "feed.md"
    if not feed.is_file():
        return []
    lines = [
        ln.strip()
        for ln in feed.read_text(encoding="utf-8", errors="replace").splitlines()
        if ln.strip().startswith("-")
    ]
    return lines[-limit:]


def refresh_estado_vivo() -> dict[str, Any]:
    """Regenerate HUB/ESTADO_VIVO.md for AG-25 and human/IA mandatory reads."""
    live = get_coordination_live()
    rev = live.get("revision", 0)
    unread = live.get("unread_messages", {})
    projections = live.get("projections") if isinstance(live.get("projections"), dict) else {}
    tasks = list(projections.get("active_tasks") or []) + list(projections.get("waiting_or_blocked") or [])
    feed = _recent_feed_lines()
    priority = live.get("current_priority") or {}

    lines = [
        "# ESTADO VIVO — coordinación RalfIA",
        "",
        f"**Revisión:** `{rev}` · **Actualizado:** {live.get('updated_at_display', '—')} (auto AG-25)",
        "",
        "> MCP: `get_coordination_live()` · al terminar: `ack_coordination_revision(agent, revision)`.",
        "",
        "---",
        "",
        "## 1. Lectura obligatoria",
        "",
    ]
    for i, path in enumerate(MANDATORY_READS, 1):
        lines.append(f"{i}. `{path}`")
    lines.extend(["", "## 2. Órdenes ops (muestra)", ""])
    if tasks:
        for t in tasks[:12]:
            lines.append(
                f"- **{t.get('task_id')}** → `{t.get('assignee')}` · "
                f"{t.get('status', '?')} · {(t.get('title') or '')[:80]}"
            )
    else:
        lines.append("_Sin tareas en proyección activa/blocked._")
    lines.extend(["", "## 3. Mensajes abiertos por agente", ""])
    if unread:
        for agent, count in sorted(unread.items()):
            lines.append(f"- **{agent}**: {count}")
    else:
        lines.append("_Sin mensajes open._")
    lines.extend(["", "## 4. Feed reciente", ""])
    lines.extend(feed or ["_Sin feed._"])
    if priority:
        lines.extend(["", "## 5. Prioridad", "", f"**{priority.get('title', '—')}**"])
        if priority.get("summary"):
            lines.append(str(priority["summary"]))
    lines.extend(["", f"_Generado automáticamente · revisión {rev}_", ""])
    ESTADO_VIVO_PATH.parent.mkdir(parents=True, exist_ok=True)
    ESTADO_VIVO_PATH.write_text("\n".join(lines), encoding="utf-8")
    return {"ok": True, "path": str(ESTADO_VIVO_PATH), "revision": rev}


def ack_coordination_revision(agent: str, revision: int) -> dict[str, Any]:
    agent_n = (agent or "").strip().lower()
    if not agent_n:
        return {"ok": False, "error": "agent required"}
    state = mongo_store.get_coordination_state(STATE_KEY)
    st = (state.get("state") or {}) if state.get("ok") else {}
    current_rev = int(st.get("revision") or 0)
    if revision != current_rev:
        return {"ok": False, "error": f"revision mismatch: current is {current_rev}, got {revision}"}
    acks = st.get("agent_acks") or {}
    acks[agent_n] = {"revision": revision, "acked_at": _now(), "acked_at_display": _now_display()}
    new_state = {**st, "agent_acks": acks}
    mongo_store.upsert_coordination_state(key=STATE_KEY, data=new_state)
    return {"ok": True, "agent": agent_n, "revision": revision, "acked_at": acks[agent_n]["acked_at"]}


def list_ops_tasks(
    *,
    task_id: str | None = None,
    human_task_id: str | None = None,
    correlation_id: str | None = None,
    project: str | None = None,
    repo: str | None = None,
    assignee: str | None = None,
    status: str | None = None,
    date: str | None = None,
    workflow_id: str | None = None,
    run_id: str | None = None,
    group_by_human: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    """Superficie canónica de búsqueda de tareas en la proyección de MongoDB."""
    db = mongo_store.get_db()
    query: dict[str, Any] = {}
    if human_task_id:
        from inneros_core_runtime.human_task_id import normalize_human_task_id

        alias = normalize_human_task_id(human_task_id)
        query["$or"] = [{"human_task_id": alias}, {"task_alias": alias}]
    if task_id:
        query["task_id"] = task_id
    if correlation_id:
        query["correlation_id"] = correlation_id
    if project:
        query["$or"] = [{"project_id": project}, {"related_project": project}]
    if repo:
        query["repo"] = repo
    if assignee:
        query["$or"] = [{"assignee": assignee.lower()}, {"assigned_to": assignee.lower()}, {"owner": assignee.lower()}]
    if status:
        query["status"] = status.lower()
    if date:
        query["created_at"] = {"$regex": f"^{date}"}
    if workflow_id:
        query["$or"] = [{"workflow_id": workflow_id}, {"evidence.workflow_id": workflow_id}]
    if run_id:
        query["$or"] = [{"run_id": run_id}, {"evidence.run_id": run_id}]

    tasks = list(db[OPS_TASKS_COL].find(query, {"_id": 0}).sort("created_at", -1).limit(limit))
    from inneros_core_runtime import human_task_id as hti
    from inneros_core_runtime.execution_binding import (
        overlay_live_binding,
        owner_execution_summary,
        resolve_execution_binding,
    )

    enriched = []
    for row in tasks:
        if not row.get("human_task_id"):
            row = {**row, "human_task_id": hti.resolve_human_task_id_for_create(row), "task_alias": hti.resolve_human_task_id_for_create(row)}
        try:
            row = overlay_live_binding(row)
            preview = resolve_execution_binding(row)
            row = {
                **row,
                "execution_binding_preview": preview,
                "owner_execution_summary": owner_execution_summary(row, preview),
            }
        except Exception:
            pass
        enriched.append({**row, "owner_list_line": hti.format_list_line(row)})
    payload: dict[str, Any] = {
        "ok": True,
        "count": len(enriched),
        "tasks": enriched,
        "query": query,
    }
    if group_by_human:
        payload["groups"] = hti.group_tasks_by_human_id(enriched)
        payload["group_count"] = len(payload["groups"])
    return payload


def create_ops_task(
    assignee: str,
    title: str,
    *,
    checklist: list[str] | str | None = None,
    evidence_required: list[str] | str | None = None,
    priority: str = "normal",
    from_agent: str = "RAFAEL",
    correlation_id: str | None = None,
    project_id: str | None = None,
    repo: str | None = None,
    base_ref: str | None = None,
    work_branch: str | None = None,
    task_class: str | None = None,
    execution_lane: str | None = None,
    provider_transport: str | None = None,
    runtime_profile: str | None = None,
    execution_policy: str | None = None,
    preferred_provider: str | None = None,
    preferred_model: str | None = None,
    idempotency_key: str | None = None,
    source_message_id: str | None = None,
    conversation_ref: str | None = None,
    related_project: str | None = None,
    objective: str | None = None,
    dispatch_mode: str | None = None,
    do_not_auto_dispatch: bool | None = None,
    model_preflight_required: bool | None = None,
    payload: dict[str, Any] | None = None,
    human_task_id: str | None = None,
    parent_task_id: str | None = None,
    supersedes_task_id: str | None = None,
    execution_node: str | None = None,
) -> dict[str, Any]:
    """Admit a task through Temporal, the only lifecycle authority."""
    title_s = (title or "").strip()
    if task_class == "coding" and execution_lane == "local_dev_swarm" and not any((repo, project_id, related_project)):
        return {"ok": False, "error": "blocked_missing_task_binding",
                "executable": False, "blockers": ["missing_repo_binding"]}
    if title_s.startswith("[Correo/"):
        assignee = "ralfia"
        preferred_provider = preferred_provider or "ralfia"
        task_class = task_class or "business_ops"
        execution_lane = execution_lane or "email_intelligence"
        dispatch_mode = dispatch_mode or "business_handoff"
        if do_not_auto_dispatch is None:
            do_not_auto_dispatch = True
    from inneros_core_runtime import agent_provider_registry as apr
    from inneros_core_runtime.execution_binding import INTERACTIVE_IDE_PROVIDERS, normalize_provider

    if not title_s.startswith("[Correo/"):
        assignee = apr.resolve_owner_dispatch_provider(
            assignee=assignee,
            preferred_provider=preferred_provider,
            title=title_s,
            objective=objective,
            payload=payload,
        )
        preferred_provider = assignee
    provider_norm = normalize_provider(preferred_provider or assignee)
    lane, provider_norm, do_not_auto_dispatch = apr.apply_create_ops_defaults(
        assignee,
        execution_lane=execution_lane,
        preferred_provider=provider_norm,
        do_not_auto_dispatch=do_not_auto_dispatch,
    )
    assignee = provider_norm
    preferred_provider = provider_norm
    lane = (lane or "").strip().lower()
    if provider_norm == "cursor" and not preferred_model:
        preferred_model = __import__("os").getenv("CURSOR_OPS_PINNED_MODEL", "composer-2.5-fast").strip()
    if not preferred_model and provider_norm in INTERACTIVE_IDE_PROVIDERS:
        # A task used to be created with preferred_model=None for every provider
        # except Cursor, so each runner had to guess its own model at claim time.
        # Pin it at creation from the same table the runners use, so the queue
        # records which model the work was meant for.
        from inneros_core_runtime.interactive_ops_runner import _DEFAULT_PINNED

        pin = _DEFAULT_PINNED.get(provider_norm)
        if pin:
            env_key, fallback = pin
            preferred_model = __import__("os").getenv(env_key, fallback).strip() or fallback
    if not lane and provider_norm == "cursor":
        lane = "cursor_interactive"
    elif not lane and provider_norm == "codex":
        lane = "codex_interactive"
    elif not lane and provider_norm in INTERACTIVE_IDE_PROVIDERS:
        lane = "interactive_ide"
    elif not lane:
        lane = "internal"
    if do_not_auto_dispatch is None and provider_norm in INTERACTIVE_IDE_PROVIDERS:
        do_not_auto_dispatch = True
    tid = (
        f"ops_{hashlib.sha256(idempotency_key.encode()).hexdigest()[:12]}"
        if idempotency_key
        else _task_id()
    )
    now = _now()
    workflow_id = f"ops_task:{tid}"
    doc = {
        "task_id": tid,
        "workflow_id": workflow_id,
        "title": title,
        "assignee": assignee.lower(),
        "assigned_to": assignee.lower(),
        "owner": assignee.lower(),
        "from_agent": from_agent,
        "priority": priority.lower(),
        "status": "queued",
        "created_at": now,
        "updated_at": now,
        "correlation_id": correlation_id or tid,
        "project_id": project_id,
        "repo": _normalize_repo_ref(repo),
        "base_ref": base_ref or "main",
        "work_branch": work_branch,
        "task_class": task_class or "coding",
        "execution_lane": lane,
        "provider_transport": provider_transport or "mcp",
        "runtime_profile": runtime_profile or "python-tests",
        "execution_policy": execution_policy or "local_first",
        "preferred_provider": preferred_provider or assignee.lower(),
        "preferred_model": preferred_model,
        "idempotency_key": idempotency_key or f"idem_{tid}",
        "source_message_id": source_message_id,
        "conversation_ref": conversation_ref,
        "related_project": related_project,
        "checklist": [checklist] if isinstance(checklist, str) else (checklist or []),
        "evidence_required": [evidence_required] if isinstance(evidence_required, str) else (evidence_required or []),
        "evidence": {},
        "revision": 1,
    }
    if objective:
        doc["objective"] = str(objective)[:8000]
    if not doc.get("repo"):
        pid = str(doc.get("related_project") or doc.get("project_id") or "").strip()
        if pid:
            try:
                from inneros_core_runtime import project_runtime_registry as prr

                resolved = prr.resolve_project(project_id=pid)
                repo_hint = ""
                if resolved.get("ok"):
                    project = resolved.get("project") if isinstance(resolved.get("project"), dict) else {}
                    repo_hint = str(project.get("repo") or "")
                else:
                    repo_hint = str(resolved.get("repo") or "")
                if not repo_hint:
                    try:
                        repo_hint = prr._repo("", pid)
                    except Exception:
                        repo_hint = ""
                if repo_hint:
                    doc["repo"] = _normalize_repo_ref(repo_hint)
            except Exception:
                pass
    if not doc.get("repo") and (objective or title):
        try:
            from inneros_core_runtime import interactive_ops_runner as _ior
            from inneros_core_runtime import ops_worktree_policy as owp

            probe = {
                "title": title_s,
                "objective": doc.get("objective") or objective,
                "payload": doc.get("payload") if isinstance(doc.get("payload"), dict) else {},
                "task_class": doc.get("task_class"),
            }
            if not owp.worktree_explicitly_optional(probe):
                inferred = _ior._infer_repo_from_task(probe)
                if inferred and not owp.is_false_repo_slug(inferred):
                    doc["repo"] = _normalize_repo_ref(inferred)
        except Exception:
            pass
    if doc.get("repo"):
        try:
            from inneros_core_runtime import ops_worktree_policy as owp

            clean = owp.sanitize_repo_field(doc)
            if clean is None:
                doc.pop("repo", None)
            else:
                doc["repo"] = clean
        except Exception:
            pass
    if dispatch_mode:
        doc["dispatch_mode"] = dispatch_mode
    if do_not_auto_dispatch is not None:
        doc["do_not_auto_dispatch"] = bool(do_not_auto_dispatch)
    if model_preflight_required is not None:
        doc["model_preflight_required"] = bool(model_preflight_required)
    if payload:
        doc["payload"] = dict(payload)
        for key in (
            "dispatch_mode",
            "do_not_auto_dispatch",
            "model_preflight_required",
            "automatic_model_fallback_allowed",
            "contract_revision",
            "assignment_override",
            "human_task_id",
            "task_alias",
            "parent_task_id",
            "supersedes_task_id",
            "existing_task_id",
        ):
            if key in payload and key not in doc:
                doc[key] = payload[key]
    if human_task_id:
        doc["human_task_id"] = human_task_id
        doc["task_alias"] = human_task_id
    if parent_task_id:
        doc["parent_task_id"] = parent_task_id
    if supersedes_task_id:
        doc["supersedes_task_id"] = supersedes_task_id

    from inneros_core_runtime import human_task_id as hti

    hti.attach_human_task_id(doc)

    from inneros_core_runtime import ops_execution_node_routing as oenr

    doc = oenr.apply_execution_node_at_create(doc, execution_node)

    from inneros_core_runtime import ops_task_admission as ota

    doc = ota.normalize_ops_admission(doc)

    from inneros_core_runtime import ops_create_binding_validate as ocbv

    binding_val = ocbv.validate_ops_binding(doc)
    doc = binding_val.get("task") or doc
    if not binding_val.get("ok"):
        blockers = binding_val.get("blockers") or []
        primary = str((blockers[0] or {}).get("code") or "binding_blocked")
        doc["status"] = "blocked"
        doc["claim_error"] = primary
        doc["binding_blockers"] = blockers
        doc["do_not_auto_dispatch"] = True
        payload = dict(doc.get("payload") or {})
        # binding_val["task"] IS doc itself (validate_ops_binding returns the
        # normalized task it was handed). Storing the whole envelope nested the
        # document inside its own payload, so the structure became cyclic:
        # json.dumps raised "Circular reference detected" and Temporal refused
        # every admission with that error. Keep only the verdict, never the task.
        payload["binding_validation"] = {
            "ok": binding_val.get("ok"),
            "executable": binding_val.get("executable"),
            "blockers": blockers,
        }
        doc["payload"] = payload
    elif str(doc.get("status") or "").lower() == "queued":
        doc.setdefault("status", "queued")

    if idempotency_key:
        try:
            prior = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
            if prior and str(prior.get("run_id") or "").strip():
                from inneros_core_runtime import ops_coordination_evidence_routing as ocer

                return ocer.idempotent_create_ops_task_replay(prior)
        except Exception:
            pass

    from inneros_core_runtime import durable_coordination_spine

    started = durable_coordination_spine.start_task_workflow(doc)
    if not started.get("ok"):
        # Temporal is the execution spine, not the ledger. Refusing to record the
        # task because admission failed lost the owner's order entirely: the
        # request returned an error, nothing was written, and the work vanished
        # from the queue with no trace to retry. Persist it as an unadmitted
        # request instead, so it is visible, retryable, and never silently gone.
        pending = dict(doc)
        pending["status"] = "pending_temporal_admission"
        pending["do_not_auto_dispatch"] = True
        pending["admission_error"] = "temporal_task_admission_failed"
        pending["admission_details"] = started
        pending["updated_at"] = _now()
        try:
            mongo_store.get_db()[OPS_TASKS_COL].update_one(
                {"task_id": tid}, {"$set": pending}, upsert=True
            )
        except Exception:
            pass
        return {
            "ok": False,
            "error": "temporal_task_admission_failed",
            "task_id": tid,
            "workflow_id": workflow_id,
            "details": started,
            "persisted": True,
            "retryable": True,
            "detail": (
                "Temporal did not admit the task. It is stored as "
                "pending_temporal_admission so it can be retried rather than lost."
            ),
        }
    doc["run_id"] = started.get("run_id")
    try:
        mongo_store.get_db()[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {"$set": doc},
            upsert=True,
        )
    except Exception:
        pass
    from inneros_core_runtime.execution_binding import owner_execution_summary, resolve_execution_binding

    binding_preview = resolve_execution_binding(doc)
    owner_summary = owner_execution_summary(doc, binding_preview)
    doc["execution_binding_preview"] = binding_preview
    doc["owner_execution_summary"] = owner_summary
    auth_fields: dict[str, Any] = {}
    if binding_preview.get("allowed") and binding_preview.get("runner") == "internal_bounded_local":
        auth_ts = _now()
        auth_fields = {
            "owner_authorized_at": auth_ts,
            "owner_authorization_channel": "auto_internal_bounded",
            "owner_approved": True,
        }
        doc.update(auth_fields)
    try:
        mongo_store.get_db()[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {
                "$set": {
                    "execution_binding_preview": binding_preview,
                    "owner_execution_summary": owner_summary,
                    **auth_fields,
                }
            },
        )
    except Exception:
        pass
    try:
        from inneros_core_runtime.notifications.ops_task_alerts import notify_ops_owner_authorization_request

        notify_ops_owner_authorization_request(doc, binding=binding_preview, source_agent=from_agent)
    except Exception:
        pass

    _publish_task_event(
        "task.created",
        doc,
        actor=from_agent,
        status="queued",
        payload={
            "workflow_id": workflow_id,
            "run_id": started.get("run_id"),
            "execution_binding": binding_preview,
        },
    )
    try:
        from inneros_core_runtime import ops_coordination_broadcast as ocb

        ocb.fanout_ops_phase(doc, phase="created", actor=from_agent)
    except Exception:
        pass
    bump_revision(reason=f"create_ops_task: {tid}", source=from_agent)
    owner_ref = hti.owner_reference_bundle(doc)
    from inneros_core_runtime import ops_coordination_evidence_routing as ocer

    return ocer.normalize_create_ops_task_tool_result(
        {
            "ok": True,
            "task_id": tid,
            "workflow_id": workflow_id,
            "run_id": started.get("run_id"),
            "authority": "temporal",
            "execution_binding_preview": binding_preview,
            "owner_execution_summary": owner_summary,
            "execution_node": doc.get("target_execution_node"),
            "execution_node_reason": doc.get("execution_node_resolved_reason"),
            "human_task_id": doc.get("human_task_id"),
            "correlation_id": doc.get("correlation_id"),
            "source_message_id": doc.get("source_message_id") or "",
            "owner_reference": owner_ref,
            "owner_reference_line": owner_ref.get("line") or "",
            "owner_say_to_user_es": owner_ref.get("owner_say_to_user_es")
            or (
                f"Orden OPS registrada. Correlación: {owner_ref.get('pocket_line') or owner_ref.get('line')}."
            ),
            "owner_pocket_line": owner_ref.get("pocket_line") or "",
            "task": doc,
        }
    )


def heartbeat_ops_task(
    task_id: str,
    actor: str = "system",
    *,
    phase: str = "",
    current_step: str = "",
    last_progress: str = "",
    attempt: int = 1,
    next_action: str | None = None,
    blocker: str | None = None,
    files_touched: list[str] | None = None,
) -> dict[str, Any]:
    """Send a worker heartbeat to the canonical Temporal workflow."""
    now = _now()
    hb_data = {
        "actor": actor,
        "at": now,
        "phase": phase,
        "current_step": current_step,
        "last_progress": last_progress,
        "attempt": attempt,
        "next_action": next_action,
        "blocker": blocker,
        "files_touched": files_touched or [],
    }
    from inneros_core_runtime import durable_coordination_spine

    signalled = durable_coordination_spine.signal_task_workflow(task_id, "heartbeat", hb_data)
    return {
        **signalled,
        "heartbeat": hb_data,
        "authority": "temporal",
    }


def update_ops_task_state(
    task_id: str,
    status: str,
    *,
    actor: str = "system",
    evidence: dict[str, Any] | None = None,
    expected_revision: int | None = None,
    force_handoff: bool = False,
) -> dict[str, Any]:
    """Route lifecycle commands to Temporal; never write task state directly."""
    normalized = (status or "").strip().lower()
    from inneros_core_runtime import durable_coordination_spine

    if normalized in {"cancelled", "canceled"}:
        reason = str((evidence or {}).get("reason") or f"cancelled by {actor}")
        return durable_coordination_spine.signal_task_workflow(task_id, "cancel", reason)
    if normalized in {"approved", "approve"}:
        return durable_coordination_spine.signal_task_workflow(
            task_id,
            "approve",
            {
                "actor": actor,
                "evidence": evidence or {},
                "expected_revision": expected_revision,
            },
        )
    if normalized in {"verification", "candidate_result"}:
        return durable_coordination_spine.signal_task_workflow(
            task_id,
            "record_candidate_result",
            {
                "result": normalized,
                "actor": actor,
                "evidence": evidence or {},
                "expected_revision": expected_revision,
            },
        )
    return {
        "ok": False,
        "error": "temporal_owns_task_lifecycle",
        "task_id": task_id,
        "requested_status": normalized,
        "allowed_commands": ["cancelled", "approved", "verification"],
        "authority": "temporal",
    }


def complete_ops_task(
    task_id: str,
    *,
    status: str = "completed",
    actor: str = "system",
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reject direct completion; only the Temporal verification gate may close."""
    return {
        "ok": False,
        "error": "direct_completion_forbidden",
        "task_id": task_id,
        "requested_status": status,
        "authority": "temporal",
        "next_action": "submit candidate evidence to the running workflow",
    }
