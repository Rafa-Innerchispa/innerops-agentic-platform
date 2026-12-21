"""Intel OPS supervisor: versioned Mongo memory + AG-61/62 review (advisory, fail-closed reopen).

Separates deterministic verification (AG-61) from semantic/advisory judgment (AG-62).
No secrets or full chat transcripts in persisted memory by default.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from raphiia_openai import mongo_store

MEMORY_COL = "inneros_ops_supervisor_memory"
CERT_HISTORY_COL = "inneros_ops_review_certification_history"

AG61_ID = "AG-61"
AG62_ID = "AG-62"
AG61_MODEL = "deterministic-rules-v1"
AG62_MODEL = "advisory-rubric-v1"

_SECRET_RE = re.compile(
    r"(api[_-]?key|secret|password|token|bearer\s+[a-z0-9._-]{8,}|sk-[a-z0-9]{20,})",
    re.I,
)
_MAX_SUMMARY = 12_000
_MAX_ROLLING = 6_000
_MAX_EVENT_DETAIL = 2_000
_DEFAULT_REOPEN_LIMIT = 2


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _memory_id(project_id: str, task_id: str, attempt_id: str) -> str:
    seed = f"{project_id}|{task_id}|{attempt_id}".encode("utf-8")
    return hashlib.sha256(seed).hexdigest()[:24]


def _redact(text: str, *, max_len: int = 4000) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    out = _SECRET_RE.sub("[REDACTED]", raw)
    return out[:max_len]


def _load_task(task_id: str) -> dict[str, Any] | None:
    tid = (task_id or "").strip()
    if not tid:
        return None
    return mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})


def _payload_permissions(task: dict[str, Any]) -> dict[str, Any]:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    return {
        "owner_approved": bool(payload.get("owner_approved") or task.get("owner_authorized_at")),
        "no_production_deploy": bool(payload.get("no_production_deploy", True)),
        "external_api_spend_authorized": bool(payload.get("external_api_spend_authorized")),
        "local_first": bool(payload.get("local_first", True)),
        "expires_at": payload.get("authorization_expires_at") or task.get("lease_until"),
    }


def bootstrap_memory_from_task(
    task: dict[str, Any],
    *,
    attempt_id: str = "primary",
    actor: str = "intel_supervisor",
) -> dict[str, Any]:
    """Seed supervisor memory from live OPS document (idempotent if revision unchanged)."""
    task_id = str(task.get("task_id") or "")
    project_id = str(task.get("project_id") or task.get("related_project") or "inneros-coordination")
    mid = _memory_id(project_id, task_id, attempt_id)
    db = mongo_store.get_db()
    existing = db[MEMORY_COL].find_one({"memory_id": mid}, {"_id": 0})
    task_rev = int(task.get("revision") or 0)
    if existing and int(existing.get("ops_revision_seed") or 0) >= task_rev:
        return {"ok": True, "memory_id": mid, "memory": existing, "idempotent": True}

    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    criteria = list(task.get("evidence_required") or payload.get("evidence_required") or [])
    doc: dict[str, Any] = {
        "memory_id": mid,
        "project_id": project_id,
        "task_id": task_id,
        "attempt_id": attempt_id,
        "memory_revision": int((existing or {}).get("memory_revision") or 0) + (0 if not existing else 1),
        "ops_revision_seed": task_rev,
        "original_objective": _redact(str(task.get("objective") or task.get("title") or ""), max_len=8000),
        "acceptance_criteria": criteria[:40],
        "checkpoint_sha": str(task.get("git_baseline_sha") or task.get("checkpoint_sha") or ""),
        "worktree": str(task.get("worktree") or task.get("local_worktree") or ""),
        "work_branch": str(task.get("work_branch") or ""),
        "repo": str(task.get("repo") or ""),
        "tests": {},
        "pending": list(payload.get("pending_items") or [])[:40],
        "permissions": _payload_permissions(task),
        "decisions": list((existing or {}).get("decisions") or [])[-80:],
        "events": list((existing or {}).get("events") or [])[-120:],
        "incremental_summary": _redact(str((existing or {}).get("incremental_summary") or ""), max_len=_MAX_ROLLING),
        "source_refs": _merge_source_refs(existing, task),
        "effective_agent_id": str(task.get("claimed_by") or task.get("assignee") or ""),
        "effective_model": str(task.get("effective_model") or task.get("preferred_model") or ""),
        "acl": {
            "owner": str(task.get("owner") or "RAFAEL").upper(),
            "readers": ["cursor", "chatgpt", "codex", "antigravity", AG61_ID, AG62_ID],
            "writers": ["intel_supervisor", "cursor", AG61_ID, AG62_ID],
        },
        "updated_at": _now(),
        "updated_by": actor,
    }
    if not existing:
        doc["memory_revision"] = 1
        doc["created_at"] = _now()
        doc["events"].append(
            {"type": "MEMORY_BOOTSTRAPPED", "at": doc["created_at"], "actor": actor, "detail": f"ops_revision={task_rev}"}
        )
    db[MEMORY_COL].update_one({"memory_id": mid}, {"$set": doc}, upsert=True)
    saved = db[MEMORY_COL].find_one({"memory_id": mid}, {"_id": 0})
    return {"ok": True, "memory_id": mid, "memory": saved, "idempotent": False}


def _merge_source_refs(existing: dict[str, Any] | None, task: dict[str, Any]) -> list[dict[str, str]]:
    refs: list[dict[str, str]] = list((existing or {}).get("source_refs") or [])
    seen = {f"{r.get('kind')}:{r.get('ref')}" for r in refs}

    def _add(kind: str, ref: str) -> None:
        key = f"{kind}:{ref}"
        if ref and key not in seen:
            refs.append({"kind": kind, "ref": ref})
            seen.add(key)

    _add("mongo", f"{OPS_TASKS_COL}:{task.get('task_id')}")
    wt = str(task.get("worktree") or "")
    if wt:
        _add("git_worktree", wt)
    sha = str(task.get("git_baseline_sha") or "")
    if sha:
        _add("git_sha", sha)
    return refs[:60]


def get_supervisor_memory(
    *,
    project_id: str = "",
    task_id: str,
    attempt_id: str = "primary",
) -> dict[str, Any]:
    task = _load_task(task_id)
    if task and not project_id:
        project_id = str(task.get("project_id") or task.get("related_project") or "inneros-coordination")
    pid = (project_id or "inneros-coordination").strip().lower()
    mid = _memory_id(pid, task_id.strip(), attempt_id)
    doc = mongo_store.get_db()[MEMORY_COL].find_one({"memory_id": mid}, {"_id": 0})
    if not doc and task:
        boot = bootstrap_memory_from_task(task, attempt_id=attempt_id)
        doc = boot.get("memory")
    if not doc:
        return {"ok": False, "error": "supervisor_memory_not_found", "memory_id": mid, "task_id": task_id}
    pack = _compact_memory_package(doc)
    return {"ok": True, "memory_id": mid, "memory": doc, "package": pack}


def _compact_memory_package(doc: dict[str, Any], *, max_chars: int = 10_000) -> dict[str, Any]:
    summary = _redact(doc.get("incremental_summary") or "", max_len=_MAX_ROLLING)
    md = "\n".join(
        [
            "# Intel supervisor memory (compact)",
            f"- task_id: `{doc.get('task_id')}`",
            f"- attempt: {doc.get('attempt_id')}",
            f"- revision: {doc.get('memory_revision')}",
            f"- worktree: {doc.get('worktree') or 'n/a'}",
            f"- checkpoint_sha: {(doc.get('checkpoint_sha') or 'n/a')[:12]}",
            "",
            "## objective",
            _redact(doc.get("original_objective") or "", max_len=2000),
            "",
            "## pending",
            "\n".join(f"- {p}" for p in (doc.get("pending") or [])[:15]) or "- none",
            "",
            "## incremental_summary",
            summary or "(empty)",
        ]
    )
    if len(md) > max_chars:
        md = md[: max_chars - 40] + "\n…[truncated]"
    return {
        "memory_revision": doc.get("memory_revision"),
        "package_markdown": md,
        "source_refs": doc.get("source_refs") or [],
        "permissions": doc.get("permissions") or {},
    }


def upsert_supervisor_memory(
    *,
    project_id: str,
    task_id: str,
    attempt_id: str = "primary",
    expected_memory_revision: int | None = None,
    incremental_summary: str = "",
    pending: list[str] | None = None,
    checkpoint_sha: str = "",
    worktree: str = "",
    tests: dict[str, Any] | None = None,
    decision: dict[str, Any] | None = None,
    event: dict[str, Any] | None = None,
    source_refs: list[dict[str, str]] | None = None,
    actor: str = "intel_supervisor",
) -> dict[str, Any]:
    pid = project_id.strip().lower()
    tid = task_id.strip()
    mid = _memory_id(pid, tid, attempt_id)
    db = mongo_store.get_db()
    existing = db[MEMORY_COL].find_one({"memory_id": mid}, {"_id": 0})
    if not existing:
        task = _load_task(tid)
        if not task:
            return {"ok": False, "error": "task_not_found", "task_id": tid}
        bootstrap_memory_from_task(task, attempt_id=attempt_id, actor=actor)
        existing = db[MEMORY_COL].find_one({"memory_id": mid}, {"_id": 0}) or {}

    cur_rev = int(existing.get("memory_revision") or 0)
    if expected_memory_revision is not None and int(expected_memory_revision) != cur_rev:
        return {
            "ok": False,
            "error": "memory_revision_cas_conflict",
            "expected": expected_memory_revision,
            "actual": cur_rev,
        }

    patch: dict[str, Any] = {
        "updated_at": _now(),
        "updated_by": actor,
        "memory_revision": cur_rev + 1,
    }
    if incremental_summary:
        patch["incremental_summary"] = _redact(incremental_summary, max_len=_MAX_SUMMARY)
    if pending is not None:
        patch["pending"] = [str(x).strip() for x in pending if str(x).strip()][:40]
    if checkpoint_sha:
        patch["checkpoint_sha"] = checkpoint_sha.strip()[:64]
    if worktree:
        patch["worktree"] = worktree.strip()[:500]
    if tests is not None:
        patch["tests"] = {k: tests[k] for k in ("ok", "exit_code", "summary", "command") if k in tests}

    push_decisions = list(existing.get("decisions") or [])
    if decision:
        dec = {
            "at": _now(),
            "actor": (decision.get("actor") or actor)[:80],
            "agent_role": decision.get("agent_role") or AG62_ID,
            "summary": _redact(str(decision.get("summary") or ""), max_len=1200),
            "model": str(decision.get("model") or AG62_MODEL),
            "cost_usd": decision.get("cost_usd"),
            "rubric": decision.get("rubric") or {},
            "evidence_refs": list(decision.get("evidence_refs") or [])[:20],
            "verdict": decision.get("verdict"),
        }
        push_decisions.append(dec)
        patch["decisions"] = push_decisions[-80:]

    push_events = list(existing.get("events") or [])
    if event:
        ev = {
            "type": str(event.get("type") or "NOTE")[:64],
            "at": _now(),
            "actor": (event.get("actor") or actor)[:80],
            "detail": _redact(str(event.get("detail") or ""), max_len=_MAX_EVENT_DETAIL),
        }
        push_events.append(ev)
        patch["events"] = push_events[-120:]

    if source_refs:
        merged = _merge_source_refs(existing, {"task_id": tid})
        for ref in source_refs:
            kind = str(ref.get("kind") or "ref")
            r = str(ref.get("ref") or "")
            if r:
                merged.append({"kind": kind, "ref": r})
        patch["source_refs"] = merged[:60]

    filt: dict[str, Any] = {"memory_id": mid, "memory_revision": cur_rev}
    change = db[MEMORY_COL].update_one(filt, {"$set": patch})
    if getattr(change, "modified_count", 0) != 1:
        return {"ok": False, "error": "memory_cas_race", "memory_id": mid}
    saved = db[MEMORY_COL].find_one({"memory_id": mid}, {"_id": 0})
    return {"ok": True, "memory_id": mid, "memory_revision": saved.get("memory_revision"), "memory": saved}


def ag61_deterministic_audit(task: dict[str, Any], evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    """AG-61: rules-only gate replay (independent of executor narrative)."""
    from inneros_core_runtime import ops_global_completion_gate as ogcg

    ev = dict(evidence or {})
    gate = ogcg.evaluate_global_completion(task, ev)
    temporal = gate.get("temporal_gate") if isinstance(gate.get("temporal_gate"), dict) else {}
    return {
        "ok": True,
        "agent_id": AG61_ID,
        "effective_model": AG61_MODEL,
        "independence": "code_path!=executor_complete_ops_task",
        "certification": gate.get("certification"),
        "passed": bool(gate.get("ok")),
        "reasons": list(gate.get("reasons") or []),
        "temporal_gate": temporal,
        "evidence_keys": sorted(ev.keys())[:40],
        "permissions": _payload_permissions(task),
    }


def ag62_independent_review_advisory(
    task: dict[str, Any],
    *,
    evidence: dict[str, Any] | None = None,
    rubric_notes: str = "",
    actor: str = "AG-62",
) -> dict[str, Any]:
    """AG-62: advisory overlay on AG-61 — never auto-completes or mutates OPS status."""
    det = ag61_deterministic_audit(task, evidence)
    advisory_pass = det["passed"]
    flags: list[str] = []
    ev = dict(evidence or {})
    receipt = ev.get("verified_receipt") if isinstance(ev.get("verified_receipt"), dict) else task.get("verified_receipt")
    if isinstance(receipt, dict):
        tg = receipt.get("temporal_gate") if isinstance(receipt.get("temporal_gate"), dict) else {}
        fc = int(tg.get("files_count") or 0)
        commit = str(receipt.get("commit_sha") or ev.get("commit_sha") or "")
        if commit and fc == 0:
            flags.append("files_count_zero_with_commit_sha_discrepancy")
            advisory_pass = False
    rubric = {
        "coding_vs_release": "release_deploy_not_required_unless_objective_mentions_production",
        "deterministic_base": det["passed"],
        "notes": _redact(rubric_notes, max_len=2000),
        "flags": flags,
    }
    return {
        "ok": True,
        "agent_id": AG62_ID,
        "effective_model": AG62_MODEL,
        "mode": "advisory_only",
        "human_close_required": True,
        "recommended_verdict": "PASS" if advisory_pass else "CHANGES_REQUIRED",
        "deterministic": det,
        "rubric": rubric,
        "actor": actor,
    }


def submit_review_verdict(
    task_id: str,
    *,
    verdict: str,
    summary: str,
    actor: str = "chatgpt",
    agent_role: str = AG62_ID,
    model: str = "",
    cost_usd: float | None = None,
    rubric: dict[str, Any] | None = None,
    evidence: dict[str, Any] | None = None,
    project_id: str = "",
    attempt_id: str = "primary",
) -> dict[str, Any]:
    """Record advisory verdict in supervisor memory; does not close OPS."""
    task = _load_task(task_id)
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": task_id}
    if agent_role == AG61_ID:
        audit = ag61_deterministic_audit(task, evidence)
        summary = summary or "; ".join(audit.get("reasons") or [])[:500]
        model = model or AG61_MODEL
        verdict = "PASS" if audit["passed"] else "FAIL"
        rubric = rubric or {"deterministic": audit}
    elif agent_role == AG62_ID:
        adv = ag62_independent_review_advisory(task, evidence=evidence, rubric_notes=summary, actor=actor)
        if not model:
            model = AG62_MODEL
        rubric = rubric or adv.get("rubric")
        if verdict.upper() not in {"PASS", "FAIL", "CHANGES_REQUIRED", "ADVISORY"}:
            verdict = adv.get("recommended_verdict") or "ADVISORY"

    pid = project_id or str(task.get("project_id") or task.get("related_project") or "inneros-coordination")
    mem = upsert_supervisor_memory(
        project_id=pid,
        task_id=task_id,
        attempt_id=attempt_id,
        decision={
            "actor": actor,
            "agent_role": agent_role,
            "summary": summary,
            "model": model or AG62_MODEL,
            "cost_usd": cost_usd,
            "rubric": rubric or {},
            "verdict": verdict.upper(),
            "evidence_refs": [{"kind": "mongo", "ref": f"{OPS_TASKS_COL}:{task_id}"}],
        },
        event={"type": "REVIEW_VERDICT_RECORDED", "actor": actor, "detail": f"{agent_role}:{verdict}"},
        actor=actor,
    )
    notify = _notify_chatgpt_review(task_id, verdict=verdict, summary=summary, actor=actor)
    return {
        "ok": mem.get("ok", False),
        "task_id": task_id,
        "verdict": verdict.upper(),
        "advisory_only": True,
        "memory": mem,
        "chatgpt_notification": notify,
        "error": mem.get("error"),
    }


def reopen_certification_review(
    task_id: str,
    *,
    reason: str,
    owner_authorized: bool,
    expected_revision: int,
    actor: str = "RAFAEL",
    idempotency_key: str = "",
    max_reopen_attempts: int = _DEFAULT_REOPEN_LIMIT,
    respawn_temporal: bool = False,
) -> dict[str, Any]:
    """REVIEW_REOPENED: impugn completed certification → verification (CAS, same task_id)."""
    tid = task_id.strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    if not owner_authorized:
        return {"ok": False, "error": "owner_authorization_required"}
    if not reason.strip():
        return {"ok": False, "error": "reason_required"}

    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
    if not task:
        return {"ok": False, "error": "task_not_found"}
    if str(task.get("status") or "").lower() != "completed":
        return {"ok": False, "error": "not_completed", "status": task.get("status")}

    idem = (idempotency_key or f"review_reopen:{tid}:{expected_revision}").strip()
    prior = db[CERT_HISTORY_COL].find_one({"idempotency_key": idem}, {"_id": 0})
    if prior:
        return {"ok": True, "duplicate": True, "history_id": prior.get("history_id"), "task_id": tid}

    reopen_count = int(task.get("review_reopen_count") or 0)
    if reopen_count >= max_reopen_attempts:
        return {"ok": False, "error": "max_reopen_attempts_exceeded", "count": reopen_count}

    cur_rev = int(task.get("revision") or 0)
    if cur_rev != int(expected_revision):
        return {"ok": False, "error": "revision_cas_conflict", "expected": expected_revision, "actual": cur_rev}

    preserved = {
        "verified_receipt": task.get("verified_receipt"),
        "completion_certification": task.get("completion_certification"),
        "verified_evidence": task.get("verified_evidence"),
        "commit_sha": (task.get("verified_receipt") or {}).get("commit_sha") if isinstance(task.get("verified_receipt"), dict) else None,
    }
    history_id = hashlib.sha256(f"{tid}:{cur_rev}:{idem}".encode()).hexdigest()[:20]
    hist_doc = {
        "history_id": history_id,
        "event": "REVIEW_REOPENED",
        "task_id": tid,
        "idempotency_key": idem,
        "from_status": "completed",
        "to_status": "verification",
        "from_revision": cur_rev,
        "to_revision": cur_rev + 1,
        "preserved_certification": preserved,
        "reason": _redact(reason, max_len=2000),
        "actor": actor,
        "owner_authorized": True,
        "respawn_temporal": bool(respawn_temporal),
        "immutable": True,
        "at": _now(),
    }
    db[CERT_HISTORY_COL].insert_one(hist_doc)

    patch = {
        "status": "verification",
        "revision": cur_rev + 1,
        "updated_at": _now(),
        "updated_by": actor.lower(),
        "review_reopened_at": _now(),
        "review_reopen_count": reopen_count + 1,
        "review_reopen_reason": _redact(reason, max_len=2000),
        "prior_verified_receipt": preserved.get("verified_receipt"),
        "completion_certification": "REVIEW_REOPENED",
        "pending_human_reclose": True,
    }
    filt = {"task_id": tid, "status": "completed", "revision": cur_rev}
    change = db[OPS_TASKS_COL].update_one(filt, {"$set": patch})
    if getattr(change, "modified_count", 0) != 1:
        return {"ok": False, "error": "reopen_cas_race", "task_id": tid}

    project_id = str(task.get("project_id") or task.get("related_project") or "inneros-coordination")
    upsert_supervisor_memory(
        project_id=project_id,
        task_id=tid,
        event={"type": "REVIEW_REOPENED", "actor": actor, "detail": reason},
        incremental_summary=f"REVIEW_REOPENED rev {cur_rev+1}: {reason[:400]}",
        actor=actor,
    )

    temporal_out: dict[str, Any] = {"skipped": True, "reason": "respawn_temporal_false_by_default"}
    if respawn_temporal:
        from inneros_core_runtime.ops_temporal_recovery import reopen_ops_temporal_execution

        temporal_out = reopen_ops_temporal_execution(tid, reason=reason)

    notify = _notify_chatgpt_review(tid, verdict="REVIEW_REOPENED", summary=reason, actor=actor)
    task2 = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
    return {
        "ok": True,
        "task_id": tid,
        "status": "verification",
        "revision": task2.get("revision"),
        "history_id": history_id,
        "preserved": preserved,
        "temporal": temporal_out,
        "chatgpt_notification": notify,
    }


def prepare_fe48_reopen_package() -> dict[str, Any]:
    """Audit ops_3d72a497fe48 without mutating OPS (formal reopen awaits owner_authorized)."""
    tid = "ops_3d72a497fe48"
    task = _load_task(tid) or {}
    ev = dict(task.get("verified_evidence") or task.get("candidate_evidence") or {})
    if task.get("verified_receipt"):
        ev.setdefault("verified_receipt", task.get("verified_receipt"))
    ag61 = ag61_deterministic_audit(task, ev)
    ag62 = ag62_independent_review_advisory(task, evidence=ev, rubric_notes="FE48 revision55 audit")
    return {
        "ok": True,
        "task_id": tid,
        "status": task.get("status"),
        "revision": task.get("revision"),
        "preserve_commit_sha": "d256c5a62522392c96e868327f10e6e93b8e83d0",
        "ag61": ag61,
        "ag62": ag62,
        "pending_creator_core": [
            "Owner-authorized REVIEW_REOPENED on ops_3d72a497fe48 (same task_id, CAS).",
            "Reconcile temporal_gate.files_count=0 vs git show 5 files on d256c5a.",
            "MCP live tool count: distinguish coding deliverable vs release/deploy scope.",
            "Human re-close after AG-61/62 agree; do not relaunch coding without grant.",
        ],
        "mutations_performed": False,
    }


def _notify_chatgpt_review(task_id: str, *, verdict: str, summary: str, actor: str) -> dict[str, Any]:
    from inneros_core_runtime import durable_coordination_spine as spine

    idem = f"supervisor_review:{task_id}:{verdict}:{hashlib.sha256(summary.encode()).hexdigest()[:12]}"
    body = (
        f"INTEL_SUPERVISOR_REVIEW\n"
        f"task_id: {task_id}\n"
        f"verdict: {verdict}\n"
        f"actor: {actor}\n"
        f"advisory_only: true\n"
        f"---\n"
        f"{_redact(summary, max_len=3500)}"
    )
    try:
        return spine.create_durable_message(
            task_id=task_id,
            workflow_id=f"ops_task:{task_id}",
            run_id="",
            correlation_id=task_id,
            sender="intel_supervisor",
            recipient="chatgpt",
            subject=f"[INTEL_SUPERVISOR] {task_id} {verdict}",
            content=body,
            metadata={"handoff": True, "advisory": True, "verdict": verdict},
            idempotency_key=idem,
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}