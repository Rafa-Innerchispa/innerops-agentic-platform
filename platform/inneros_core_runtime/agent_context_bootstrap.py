"""Universal agent session bootstrap — agent.context.bootstrap.v1.

Composes existing stores (ai_coordination, Mongo, registry, dossiers) into one
task-scoped package. No new databases; no secrets in instruction text.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from raphiia_openai import mongo_store

CAPABILITY_ID = "agent.context.bootstrap.v1"
CHECKPOINT_COL = "inneros_agent_context_checkpoints"
OPS_TASKS_COL = "ralfia_ops_tasks"
COORD_ROOT = Path(os.getenv("RALFIA_COORDINATION_ROOT", "/home/rlopez/data/ai_coordination"))
AGENT_MAILBOX_DIRS = ("cursor", "codex", "antigravity", "gemini", "chatgpt", "qwen", "cli")

GLOBAL_AGENT_BOOTSTRAP_INSTRUCTIONS = """
# InnerOS — inicio de sesión (compacto)

0. **Chat nuevo:** seguir `docs/INNEROS_CHAT_ARRANQUE_UNIVERSAL.md` (owner) — misma secuencia para Cursor/Codex/Antigravity/ChatGPT.
1. **No confíes en el historial del chat.** Llama `agent_context_bootstrap` (o reanuda con el `checkpoint_id` del paquete).
2. **Estado vivo:** `get_coordination_live()` — campo `universal_memory`; detalle: capability `inneros.universal_memory.snapshot.v1`.
3. **Tarea OPS:** reutiliza `task_id`/correlación; verifica lease/worktree antes de escribir.
4. **Secretos:** solo `owner_vault_*` — nunca en markdown de bootstrap ni en AGENTS.md.
5. **Al cerrar fase:** `agent_context_checkpoint` con `next_action`, archivos y bloqueos.
6. **Créditos:** si `no_external_spend` / local-first → IDE handoff, no headless cloud.
""".strip()

_DEFAULT_BUDGET = 12_000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _agent_slug(agent_id: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (agent_id or "agent").strip().lower())[:40]


def _git_head(path: str) -> str:
    p = Path(path).expanduser()
    if not p.is_dir() or not (p / ".git").exists():
        return ""
    try:
        out = subprocess.run(
            ["git", "-C", str(p), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        return (out.stdout or "").strip()[:40]
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _load_ops_task(task_id: str) -> dict[str, Any] | None:
    if not task_id.strip():
        return None
    return mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": task_id.strip()}, {"_id": 0})


def _latest_checkpoint(task_id: str = "", project_id: str = "", agent_id: str = "") -> dict[str, Any] | None:
    filt: dict[str, Any] = {}
    if task_id:
        filt["task_id"] = task_id
    elif project_id:
        filt["project_id"] = project_id
    else:
        return None
    if agent_id:
        filt["agent_id"] = _agent_slug(agent_id)
    row = mongo_store.get_db()[CHECKPOINT_COL].find_one(filt, {"_id": 0}, sort=[("created_at", -1)])
    return row


def _coord_inbox_excerpt(agent_id: str, max_chars: int = 1500) -> tuple[str, list[str]]:
    from inneros_core_runtime import coordination_docs as cd

    slug = _agent_slug(agent_id)
    rel = f"{slug}/INBOX.md" if slug in {a.lower() for a in cd.MAILBOX_AGENTS} else ""
    refs: list[str] = []
    if not rel:
        return "", refs
    try:
        doc = cd.read_coordination_file(rel, max_chars=max_chars)
        content = (doc.get("content") or "").strip()
        refs.append(f"ai_coordination:{rel}")
        return content, refs
    except (ValueError, OSError):
        return "", refs


def _truncate_budget(parts: list[str], budget: int) -> tuple[str, bool]:
    text = "\n\n".join(p for p in parts if p.strip())
    if len(text) <= budget:
        return text, False
    return text[: budget - 60] + "\n\n…[bootstrap truncado por context_budget_chars]", True


def bootstrap(
    *,
    agent_id: str,
    task_id: str = "",
    project_id: str = "",
    repo: str = "",
    context_budget_chars: int = _DEFAULT_BUDGET,
    include_global_instructions: bool = True,
) -> dict[str, Any]:
    """Build task-scoped context package with verifiable source references."""
    agent = _agent_slug(agent_id)
    budget = max(2000, min(int(context_budget_chars or _DEFAULT_BUDGET), 48_000))
    sources: list[dict[str, str]] = []
    sections: list[str] = []
    metrics: dict[str, Any] = {"capability": CAPABILITY_ID, "agent_id": agent}

    if include_global_instructions:
        sections.append(GLOBAL_AGENT_BOOTSTRAP_INSTRUCTIONS)
        sources.append({"kind": "static", "ref": "inneros:GLOBAL_AGENT_BOOTSTRAP_INSTRUCTIONS"})

    from raphiia_openai import coordination_live

    live = coordination_live.get_coordination_live()
    sections.append(
        f"## Coordinación viva (revision {live.get('revision')})\n"
        f"- OPS abiertas: {live.get('open_ops_count')}\n"
        f"- Lecturas: {', '.join((live.get('mandatory_reads') or [])[:5])}"
    )
    sources.append({"kind": "mcp", "ref": "get_coordination_live"})
    metrics["coordination_revision"] = live.get("revision")

    task = _load_ops_task(task_id) if task_id else None
    if task:
        project_id = project_id or str(task.get("project_id") or task.get("related_project") or "")
        repo = repo or str(task.get("repo") or "")
        payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
        sections.append(
            "## Tarea OPS\n"
            f"- task_id: `{task.get('task_id')}`\n"
            f"- status: {task.get('status')}\n"
            f"- assignee: {task.get('assignee')}\n"
            f"- repo: {task.get('repo')}\n"
            f"- branch: {task.get('work_branch')}\n"
            f"- worktree: {task.get('worktree') or task.get('local_worktree')}\n"
            f"- execution_node: {task.get('execution_node')}\n"
            f"- objective: {(task.get('objective') or task.get('title') or '')[:1200]}"
        )
        if payload.get("project_handoff_markdown"):
            sections.append(f"## Handoff dossier (create)\n{str(payload['project_handoff_markdown'])[:4000]}")
        sources.append({"kind": "mongo", "ref": f"{OPS_TASKS_COL}:{task.get('task_id')}"})
        metrics["task_status"] = task.get("status")

    if project_id:
        from inneros_core_runtime import project_dossiers as pdoss

        try:
            handoff = pdoss.get_project_handoff(project_id, ops_limit=6, max_chars=min(6000, budget // 2))
            if handoff.get("ok"):
                sections.append(f"## Proyecto\n{handoff.get('handoff_markdown')}")
                sources.append({"kind": "mongo", "ref": f"{pdoss.COL}:{handoff.get('project_id')}"})
        except (ValueError, Exception):
            pass

    reg_path = ""
    reg_repo = repo
    if project_id or repo:
        from inneros_core_runtime import project_runtime_registry as prr

        try:
            resolved = prr.resolve_project(project_id=project_id, repo=repo)
            if resolved.get("ok"):
                project = resolved.get("project") if isinstance(resolved.get("project"), dict) else {}
                reg_path = str(resolved.get("project_path") or "")
                reg_repo = str(project.get("repo") or reg_repo)
                head = _git_head(reg_path)
                sections.append(
                    "## Project Runtime Registry\n"
                    f"- project_id: {project.get('project_id')}\n"
                    f"- repo: {reg_repo}\n"
                    f"- path: {reg_path}\n"
                    f"- git HEAD: {head or 'n/a'}"
                )
                sources.append({"kind": "registry", "ref": f"project_runtime_registry:{project.get('project_id')}"})
        except (ValueError, PermissionError, OSError):
            pass

    worktree = ""
    base_ref = "main"
    constraints: list[str] = []
    if task:
        worktree = str(task.get("worktree") or task.get("local_worktree") or reg_path)
        base_ref = str(task.get("base_ref") or "main")
        payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
        if payload.get("no_external_spend") or payload.get("allow_cloud_inference") is False:
            constraints.append("no_external_spend/local_first")
        if payload.get("interactive_handoff_only"):
            constraints.append("interactive_handoff_only")
        if task.get("do_not_auto_dispatch"):
            constraints.append("do_not_auto_dispatch")

    ck = _latest_checkpoint(task_id=task_id, project_id=project_id, agent_id=agent)
    if ck:
        sections.append(
            "## Último checkpoint\n"
            f"- checkpoint_id: `{ck.get('checkpoint_id')}`\n"
            f"- phase: {ck.get('phase')}\n"
            f"- status: {ck.get('status')}\n"
            f"- next_action: {ck.get('next_action')}\n"
            f"- notes: {(ck.get('notes') or '')[:800]}"
        )
        sources.append({"kind": "mongo", "ref": f"{CHECKPOINT_COL}:{ck.get('checkpoint_id')}"})

    inbox, inbox_refs = _coord_inbox_excerpt(agent_id, max_chars=1200)
    if inbox:
        sections.append(f"## Inbox {agent}\n{inbox}")
        for ref in inbox_refs:
            sources.append({"kind": "file", "ref": ref})

    agents_md = ""
    for root in (Path(reg_path) if reg_path else None, Path(__file__).resolve().parents[2]):
        if root and (root / "AGENTS.md").is_file():
            try:
                agents_md = (root / "AGENTS.md").read_text(encoding="utf-8")[:2500]
                sources.append({"kind": "file", "ref": str(root / "AGENTS.md")})
                break
            except OSError:
                pass
    if agents_md:
        sections.append(f"## AGENTS.md (extracto)\n{agents_md}")

    package_md, truncated = _truncate_budget(sections, budget)
    digest = hashlib.sha256(package_md.encode("utf-8")).hexdigest()[:16]
    est = _estimate_tokens(package_md)

    optional_summary = ""
    if os.getenv("INNEROS_BOOTSTRAP_LOCAL_SUMMARIZE", "").strip().lower() in {"1", "true", "yes"}:
        optional_summary = _maybe_local_summarize(package_md[: min(len(package_md), 6000)], agent_id=agent)

    structured = {
        "capability": CAPABILITY_ID,
        "agent_id": agent,
        "task_id": task_id or None,
        "project_id": project_id or None,
        "repo": reg_repo or repo or None,
        "resolved": {
            "worktree": worktree or None,
            "base_ref": base_ref,
            "work_branch": (task or {}).get("work_branch"),
            "git_head": _git_head(worktree) if worktree else "",
            "execution_node": (task or {}).get("execution_node"),
            "constraints": constraints,
        },
        "checkpoint_resume": ck.get("checkpoint_id") if ck else None,
        "sources": sources,
        "metrics": {
            **metrics,
            "package_chars": len(package_md),
            "estimated_context_tokens": est,
            "context_budget_chars": budget,
            "truncated": truncated,
            "local_summary_applied": bool(optional_summary),
        },
    }

    return {
        "ok": True,
        "capability": CAPABILITY_ID,
        "package_digest": digest,
        "package_markdown": package_md,
        "package_structured": structured,
        "local_summary": optional_summary or None,
        "resume_hint": (
            f"Reanudar: agent_context_bootstrap(agent_id={agent!r}, task_id={task_id!r}, "
            f"project_id={project_id!r})"
        ),
    }


def _maybe_local_summarize(text: str, *, agent_id: str) -> str:
    """Optional AMD/Qwen compression before external IDE — best-effort."""
    try:
        from inneros_core_runtime import ops_local_fleet_capability as olfc

        report = olfc.get_local_fleet_capability_report()
        amd = (report.get("nodes") or {}).get("amd") if isinstance(report.get("nodes"), dict) else {}
        if not amd or not amd.get("inference_reachable"):
            return ""
    except Exception:
        return ""
    prompt = (
        "Resume en español y bullets (máx 400 palabras) solo hechos accionables:\n\n" + text[:5000]
    )
    try:
        import urllib.request

        url = os.getenv("INNEROS_AMD_VLLM_CHAT_URL", "http://192.168.1.5:18000/v1/chat/completions")
        body = json.dumps(
            {
                "model": os.getenv("INNEROS_LOCAL_BOOTSTRAP_MODEL", "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ"),
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 600,
                "temperature": 0.2,
            }
        ).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choice = (data.get("choices") or [{}])[0]
        content = ((choice.get("message") or {}).get("content") or "").strip()
        return content[:3000]
    except Exception:
        return ""


def save_checkpoint(
    *,
    agent_id: str,
    task_id: str,
    phase: str,
    status: str,
    next_action: str,
    project_id: str = "",
    repo: str = "",
    files_touched: list[str] | None = None,
    blockers: list[str] | None = None,
    notes: str = "",
    quality_score: float | None = None,
    provider_usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    agent = _agent_slug(agent_id)
    if not task_id.strip() or not next_action.strip():
        return {"ok": False, "error": "task_id_and_next_action_required"}
    payload = {
        "agent_id": agent,
        "task_id": task_id.strip(),
        "project_id": project_id or None,
        "repo": repo or None,
        "phase": (phase or "work").strip()[:80],
        "status": (status or "in_progress").strip()[:40],
        "next_action": next_action.strip()[:4000],
        "files_touched": files_touched or [],
        "blockers": blockers or [],
        "notes": (notes or "")[:8000],
        "quality_score": quality_score,
        "provider_usage": provider_usage or {},
        "created_at": _now(),
    }
    payload["checkpoint_id"] = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:20]
    db = mongo_store.get_db()
    db[CHECKPOINT_COL].insert_one({**payload, "capability": CAPABILITY_ID})
    handoff_dir = COORD_ROOT / agent / "handoff"
    handoff_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = handoff_dir / f"{stamp}_{task_id.replace('/', '-')}_{payload['checkpoint_id']}.md"
    path.write_text(
        "\n".join(
            [
                f"# Agent checkpoint {CAPABILITY_ID}",
                f"- agent: {agent}",
                f"- task_id: {task_id}",
                f"- checkpoint_id: {payload['checkpoint_id']}",
                f"- phase: {payload['phase']}",
                f"- status: {payload['status']}",
                "",
                "## next_action",
                payload["next_action"],
                "",
                "## notes",
                payload["notes"] or "none",
            ]
        ),
        encoding="utf-8",
    )
    mongo_store.log_coordination(
        agent=agent.upper(),
        summary=f"{CAPABILITY_ID} checkpoint {task_id} ({status})",
        event="agent_context_checkpoint",
        project=project_id or "inneros",
        tool_used="agent_context_checkpoint",
        metadata={**payload, "handoff_path": str(path)},
    )
    try:
        from inneros_core_runtime import ide_agent_fabric as iaf

        iaf.log_project_activity(
            event="agent_context_checkpoint",
            agent_id=agent,
            project_id=project_id,
            task_id=task_id,
            summary=f"{phase}/{status}: {next_action[:240]}",
            sync_notion=True,
        )
    except Exception:
        pass
    return {
        "ok": True,
        "capability": CAPABILITY_ID,
        "checkpoint": payload,
        "handoff_path": str(path),
    }


def inject_bootstrap_into_ops_doc(doc: dict[str, Any], *, agent_id: str = "chatgpt") -> dict[str, Any]:
    """Attach bootstrap package to OPS payload at admission time."""
    task_id = str(doc.get("task_id") or "")
    project_id = str(doc.get("project_id") or doc.get("related_project") or "")
    repo = str(doc.get("repo") or "")
    assignee = str(doc.get("assignee") or doc.get("preferred_provider") or agent_id)
    try:
        pack = bootstrap(
            agent_id=assignee,
            task_id=task_id,
            project_id=project_id,
            repo=repo,
            context_budget_chars=int(os.getenv("INNEROS_BOOTSTRAP_DEFAULT_BUDGET", "10000")),
        )
    except Exception:
        return doc
    if not pack.get("ok"):
        return doc
    out = dict(doc)
    payload = dict(out.get("payload") or {})
    payload["agent_context_bootstrap_v1"] = {
        "digest": pack.get("package_digest"),
        "structured": pack.get("package_structured"),
        "estimated_context_tokens": (pack.get("package_structured") or {}).get("metrics", {}).get("estimated_context_tokens"),
    }
    payload["agent_context_markdown"] = pack.get("package_markdown")
    if pack.get("local_summary"):
        payload["agent_context_local_summary"] = pack["local_summary"]
    out["payload"] = payload
    return out


def inject_bootstrap_envelope(task: dict[str, Any], *, agent_id: str) -> dict[str, Any]:
    """Headless/CLI: merge bootstrap into executor envelope."""
    pack = bootstrap(
        agent_id=agent_id,
        task_id=str(task.get("task_id") or ""),
        project_id=str(task.get("project_id") or task.get("related_project") or ""),
        repo=str(task.get("repo") or ""),
    )
    env = dict(task)
    if pack.get("ok"):
        env["agent_context_bootstrap_v1"] = pack.get("package_structured")
        env["agent_context_markdown"] = pack.get("package_markdown")
    return env