"""AG-62 OPS Independent Reviewer — rule-first local review before COMPLETED_VERIFIED.

Read-only on code/repos; writes review verdicts via ops_task_review_cycle only.
Local-first: deterministic checks; optional Qwen synthesis when INNEROS_REVIEWER_USE_LOCAL_LLM=1.
"""

from __future__ import annotations

import json
import os
import re
import socket
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime import ops_execution_class as oec
from inneros_core_runtime import ops_task_review_cycle as otrc
from raphiia_openai import mongo_store, ralfia_time

AGENT_ID = "AG-62_OPS_INDEPENDENT_REVIEWER"
REVIEWER_ID = "AG-62"
OPS_ID_RE = re.compile(r"\b(ops_[a-f0-9]{8,})\b", re.I)

SCAN_STATUSES = frozenset({"verification", "changes_required", "failed", "partial", "pending_human_review"})
_HUMAN_ONLY = (
    "human_required",
    "approval_required",
    "do_not_retry",
    "owner_action",
    "credit_conservation",
    "pending_human_review",
)


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _baseline_evidence(task: dict[str, Any]) -> dict[str, Any]:
    cand = task.get("candidate_evidence") if isinstance(task.get("candidate_evidence"), dict) else {}
    agent = task.get("candidate_agent_result") if isinstance(task.get("candidate_agent_result"), dict) else {}
    ev = task.get("evidence") if isinstance(task.get("evidence"), dict) else {}
    hr = task.get("headless_evidence_receipt") if isinstance(task.get("headless_evidence_receipt"), dict) else {}
    merged = {**ev, **agent, **cand, **hr}
    if not _test_results_ok(merged) and isinstance(hr.get("test_results"), dict):
        merged.setdefault("test_results", hr["test_results"])
    return merged


def _task_blob(task: dict[str, Any]) -> str:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    parts = [
        str(task.get("blocker") or ""),
        str(task.get("objective") or ""),
        str(task.get("completion_gate_error") or ""),
        str(task.get("verification_error") or ""),
        str(payload.get("intent") or ""),
        str(payload.get("blocker") or ""),
    ]
    return " ".join(parts).lower()


def _is_reviewer_echo(req: str) -> bool:
    low = str(req or "").strip().lower()
    return low.startswith(
        (
            "evidence_required_pendiente:",
            "faltan_test_results",
            "falta_commit_sha",
            "categoría_human_only",
            "categoria_human_only",
            "estado_no_revisable:",
            "gate_error:",
            "ejecución_headless_activa",
            "ejecucion_headless_activa",
        )
    )


def _evidence_required(task: dict[str, Any]) -> list[str]:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    raw = payload.get("evidence_required") or task.get("evidence_required")
    items: list[str] = []
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw if str(x).strip()]
    elif isinstance(raw, str) and raw.strip():
        items = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    # Never re-ingest AG-62 checklist_pending: that nested evidence_required_pendiente:…
    return [x for x in items[:40] if not _is_reviewer_echo(x)]


def _coding_task(task: dict[str, Any]) -> bool:
    try:
        return bool(oec.is_explicit_coding_task(task))
    except Exception:
        tclass = str(task.get("task_class") or "").lower()
        return tclass in {"coding", "implementation"}


def _test_results_ok(ev: dict[str, Any]) -> bool:
    tr = ev.get("test_results")
    if isinstance(tr, dict):
        if tr.get("ok") is True:
            return True
        try:
            return int(tr.get("exit_code")) == 0
        except (TypeError, ValueError):
            pass
    if isinstance(tr, list) and tr:
        return any(isinstance(row, dict) and (row.get("ok") is True or row.get("exit_code") == 0) for row in tr)
    return False


@dataclass
class ReviewAssessment:
    task_id: str
    confidence: float
    recommended_verdict: str
    findings: str
    checklist_pending: list[str] = field(default_factory=list)
    evidence_refs: list[str] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)
    escalate_owner: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "confidence": round(self.confidence, 4),
            "recommended_verdict": self.recommended_verdict,
            "findings": self.findings,
            "checklist_pending": self.checklist_pending,
            "evidence_refs": self.evidence_refs,
            "checks": self.checks,
            "escalate_owner": self.escalate_owner,
        }


def assess_task(task: dict[str, Any]) -> ReviewAssessment:
    tid = str(task.get("task_id") or "").strip()
    status = str(task.get("status") or "").lower()
    ev = _baseline_evidence(task)
    blob = _task_blob(task)
    checks: list[dict[str, Any]] = []
    pending: list[str] = []
    refs: list[str] = []
    notes: list[str] = []
    confidence = 1.0

    def fail(msg: str, *, weight: float = 0.2, blocking: bool = True) -> None:
        nonlocal confidence
        checks.append({"ok": False, "detail": msg, "blocking": blocking})
        notes.append(msg)
        if blocking:
            pending.append(msg[:240])
        confidence = max(0.0, confidence - weight)

    def ok(msg: str) -> None:
        checks.append({"ok": True, "detail": msg, "blocking": False})

    if status not in SCAN_STATUSES:
        fail(f"estado_no_revisable:{status}", weight=0.5, blocking=True)

    if any(m in blob for m in _HUMAN_ONLY) and not str(task.get("owner_authorized_at") or "").strip():
        fail("categoría_human_only_o_aprobación_owner", weight=0.4, blocking=True)

    if _headless_still_active(task):
        fail("ejecución_headless_activa", weight=0.35, blocking=True)

    gate_err = str(task.get("completion_gate_error") or task.get("verification_error") or "").strip()
    if gate_err:
        fail(f"gate_error:{gate_err[:180]}", weight=0.3, blocking=True)
        refs.append("completion_gate_error")

    sha = str(ev.get("commit_sha") or "").strip()
    if _coding_task(task):
        if len(sha) < 7:
            fail("falta_commit_sha_en_evidencia_coding", weight=0.35, blocking=True)
        else:
            ok(f"commit_sha={sha[:12]}")
            refs.append(f"commit:{sha[:12]}")
        if not _test_results_ok(ev):
            fail("faltan_test_results_estructurados_ok", weight=0.3, blocking=True)
        else:
            ok("test_results_ok")

    for req in _evidence_required(task):
        low = req.lower()
        satisfied = False
        if "pytest" in low or "test" in low:
            satisfied = _test_results_ok(ev)
        elif "commit" in low or "sha" in low:
            satisfied = len(sha) >= 7
        elif "doc" in low or ".md" in low:
            satisfied = bool(ev.get("docs_path") or ev.get("documentation_paths") or ev.get("files_changed"))
        else:
            satisfied = req.lower() in blob or any(req.lower() in str(v).lower() for v in ev.values())
        if not satisfied:
            fail(f"evidence_required_pendiente:{req[:120]}", weight=0.15, blocking=True)
        else:
            ok(f"evidence_required_ok:{req[:80]}")

    journal = task.get("review_journal") if isinstance(task.get("review_journal"), list) else []
    if journal:
        last = journal[-1] if isinstance(journal[-1], dict) else {}
        if str(last.get("verdict") or "").upper() == "CHANGES_REQUIRED" and str(last.get("reviewer_id") or "") != REVIEWER_ID:
            for item in last.get("checklist_pending") or []:
                s = str(item).strip()
                if s and s not in pending and not _is_reviewer_echo(s):
                    pending.append(s[:240])
            notes.append("checklist_chatgpt_pendiente_conservada")

    llm_note = _optional_llm_synthesis(task, notes, checks)
    if llm_note:
        notes.append(llm_note)

    blocking_failures = [c for c in checks if not c.get("ok") and c.get("blocking")]
    escalate = confidence < 0.55 or any("human_only" in n for n in notes)

    if any(m in blob for m in _HUMAN_ONLY) and blocking_failures:
        verdict = otrc.VERDICT_BLOCKED
    elif not blocking_failures and confidence >= 0.88:
        verdict = otrc.VERDICT_PASS
    else:
        verdict = otrc.VERDICT_CHANGES_REQUIRED

    findings = "; ".join(dict.fromkeys(notes))[:4000] or "sin_hallazgos_detallados"
    return ReviewAssessment(
        task_id=tid,
        confidence=confidence,
        recommended_verdict=verdict,
        findings=findings,
        checklist_pending=pending[:40],
        evidence_refs=refs[:20],
        checks=checks,
        escalate_owner=escalate,
    )


def _optional_llm_synthesis(task: dict[str, Any], notes: list[str], checks: list[dict[str, Any]]) -> str | None:
    if not _bool_env("INNEROS_REVIEWER_USE_LOCAL_LLM", False):
        return None
    try:
        from inneros_core_runtime import openai_responses_provider as orp

        prompt = {
            "task_id": task.get("task_id"),
            "status": task.get("status"),
            "objective": (task.get("objective") or "")[:1500],
            "notes": notes[:12],
            "checks": checks[-12:],
        }
        resp = orp.call_qwen_local(
            json.dumps(prompt, ensure_ascii=False)[:6000],
            system_prompt=(
                "Eres revisor OPS InnerOS. Responde una sola línea JSON: "
                '{"summary":"...","risk":"low|medium|high"} sin secretos.'
            ),
            max_tokens=180,
        )
        text = str(resp.get("text") or "").strip()
        if text and len(text) < 500:
            return f"llm_synthesis:{text[:240]}"
    except Exception:
        return None
    return None


def _headless_still_active(task: dict[str, Any]) -> bool:
    """PID leftovers after headless_complete must not block AG-62 (ChatGPT canary)."""
    if str(task.get("headless_execution_finished_at") or "").strip():
        return False
    raw = str(task.get("headless_execution_pid") or "").strip()
    if not raw:
        return False
    try:
        pid = int(raw)
    except (TypeError, ValueError):
        return False
    try:
        from inneros_core_runtime.process_liveness import pid_alive

        return bool(pid_alive(pid))
    except Exception:
        return True


def should_review(task: dict[str, Any]) -> bool:
    verdict = str(task.get("review_verdict") or "").upper()
    if verdict in {otrc.VERDICT_PASS, otrc.VERDICT_BLOCKED}:
        return False
    status = str(task.get("status") or "").lower()
    if status not in SCAN_STATUSES:
        return False
    if status in {"blocked", "pending_human_review"}:
        return False
    if otrc._changes_attempt_count(task) >= otrc.MAX_REVIEW_ATTEMPTS:
        return False
    if _headless_still_active(task):
        return False
    if status == "claimed":
        return False
    return True


def review_ops_task(
    task_id: str,
    *,
    dry_run: bool = True,
    apply_verdict: bool | None = None,
    notify_owner: bool | None = None,
) -> dict[str, Any]:
    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}

    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": tid}

    assessment = assess_task(task)
    if (
        assessment.recommended_verdict == otrc.VERDICT_CHANGES_REQUIRED
        and otrc._changes_attempt_count(task) >= otrc.MAX_REVIEW_ATTEMPTS
    ):
        assessment.recommended_verdict = otrc.VERDICT_BLOCKED
        assessment.findings = (
            f"review_attempts_exhausted:{otrc.MAX_REVIEW_ATTEMPTS}; " + (assessment.findings or "")
        )[:4000]
        assessment.escalate_owner = True
    auto_pass = apply_verdict if apply_verdict is not None else _bool_env("INNEROS_INDEPENDENT_REVIEWER_AUTO_APPLY", False)
    fail_closed_auto = (
        apply_verdict is None
        and not dry_run
        and assessment.recommended_verdict in {otrc.VERDICT_CHANGES_REQUIRED, otrc.VERDICT_BLOCKED}
        and _bool_env("INNEROS_INDEPENDENT_REVIEWER_AUTO_APPLY_CHANGES", True)
    )
    should_apply = bool(auto_pass) or fail_closed_auto
    if apply_verdict is False:
        should_apply = False
    owner_notify = notify_owner if notify_owner is not None else assessment.escalate_owner

    out: dict[str, Any] = {
        "ok": True,
        "agent_id": AGENT_ID,
        "reviewer_id": REVIEWER_ID,
        "dry_run": dry_run or not should_apply,
        "assessment": assessment.as_dict(),
        "status_before": task.get("status"),
    }

    if dry_run or not should_apply:
        out["note"] = "assessment_only"
        if owner_notify:
            _notify_owner_assessment(task, assessment)
        return out

    verdict_out = otrc.submit_review_verdict(
        tid,
        verdict=assessment.recommended_verdict,
        reviewer_id=REVIEWER_ID,
        findings=assessment.findings,
        checklist_pending=assessment.checklist_pending,
        evidence_refs=assessment.evidence_refs,
    )
    out["verdict_submit"] = verdict_out
    out["ok"] = bool(verdict_out.get("ok"))
    if owner_notify:
        _notify_owner_assessment(task, assessment, applied=True)
    return out


def scan_ops_for_review(*, limit: int = 15) -> list[dict[str, Any]]:
    db = mongo_store.get_db()
    cutoff = datetime.now(timezone.utc) - timedelta(days=14)
    query = {
        "status": {"$in": sorted(SCAN_STATUSES)},
        "updated_at": {"$gte": cutoff.isoformat()},
        "review_verdict": {"$ne": otrc.VERDICT_PASS},
    }
    cursor = (
        db[OPS_TASKS_COL]
        .find(query, {"_id": 0})
        .sort("updated_at", -1)
        .limit(max(1, min(int(limit or 15), 50)))
    )
    rows: list[dict[str, Any]] = []
    for task in cursor:
        if not should_review(task):
            continue
        rows.append(
            {
                "task_id": task.get("task_id"),
                "status": task.get("status"),
                "review_verdict": task.get("review_verdict"),
                "assignee": task.get("assignee"),
                "preview": assess_task(task).as_dict(),
            }
        )
    return rows


def review_ops_queue(
    *,
    limit: int = 10,
    dry_run: bool = True,
    apply_verdict: bool | None = None,
) -> dict[str, Any]:
    candidates = scan_ops_for_review(limit=limit)
    results: list[dict[str, Any]] = []
    for row in candidates:
        tid = str(row.get("task_id") or "")
        if not tid:
            continue
        results.append(review_ops_task(tid, dry_run=dry_run, apply_verdict=apply_verdict))
    payload = {
        "ok": True,
        "agent_id": AGENT_ID,
        "node": socket.gethostname(),
        "dry_run": dry_run,
        "scanned": len(candidates),
        "results": results,
        "at": ralfia_time.now_utc_iso(),
    }
    mongo_store.upsert_coordination_state(key=f"ops_independent_reviewer:{socket.gethostname()}", data=payload)
    return payload


def parse_message(message: str) -> tuple[str | None, bool]:
    """Return (task_id, scan_all)."""
    raw = (message or "").strip()
    if not raw or raw.lower() in {"scan", "cola", "queue", "all"}:
        return None, True
    m = OPS_ID_RE.search(raw)
    if m:
        return m.group(1).lower(), False
    if raw.lower().startswith("ops_"):
        return raw.split()[0].lower(), False
    return None, True


def _notify_owner_assessment(task: dict[str, Any], assessment: ReviewAssessment, *, applied: bool = False) -> None:
    try:
        from inneros_core_runtime.notifications import inneros_ntfy_client as ntfy
        from inneros_core_runtime.notifications import inneros_owner_message as iom

        tid = str(task.get("task_id") or assessment.task_id)
        verb = assessment.recommended_verdict
        suffix = " (aplicado)" if applied else " (solo evaluación)"
        detail = (
            f"Revisor {REVIEWER_ID}: {verb}{suffix}. "
            f"Confianza={assessment.confidence:.2f}. "
            f"{assessment.findings[:500]}"
        )
        title, body = iom.format_owner_push(task, event="verification", headline=f"Revisión {verb}", detail=detail)
        if ntfy.configured():
            ntfy.publish(body, title=title, priority="high", tags=["mag", "clipboard"])
    except Exception:
        pass


def write_evidence(report: dict[str, Any]) -> str:
    root = Path(os.getenv("INNEROS_PLATFORM_ROOT", "")).expanduser()
    if not root or not root.is_dir():
        root = Path(__file__).resolve().parents[2]
    ev_dir = root / "var" / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = ev_dir / f"ops_independent_reviewer_{stamp}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return str(path)