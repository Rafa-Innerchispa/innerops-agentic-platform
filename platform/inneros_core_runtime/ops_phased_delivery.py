"""Phased OPS delivery: salvage verifiable work instead of all-or-nothing failure."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from inneros_core_runtime import execution_receipts as receipts

PHASE_CODE = "code"
PHASE_VERIFY = "verify"
PHASE_MEDIA = "media"
PHASE_PUBLISH = "publish"
DEFAULT_PHASE_ORDER = (PHASE_CODE, PHASE_VERIFY, PHASE_MEDIA, PHASE_PUBLISH)

_MEDIA_KEYWORDS = (
    "video",
    "render",
    "studio",
    "devpost",
    "youtube",
    "tiktok",
    "thumbnail",
    "media",
    "animación",
    "animation",
    "clip",
)
_PUBLISH_KEYWORDS = (
    "publish",
    "deploy",
    "production",
    "go live",
    "go-live",
    "pr merge",
    "merge pr",
    "despliegue",
    "publicar",
)
_CODE_KEYWORDS = (
    "implement",
    "coding",
    "fix",
    "repair",
    "feature",
    "refactor",
    "code",
    "pr ",
    "pull request",
    "pytest",
    "test",
)

_BINDING_BLOCK_MARKERS = (
    "command_not_allowlisted",
    "non_allowlisted",
    "repo_required",
    "worktree_missing",
    "worktree path does not exist",
    "text_only_headless",
    "binding_block",
    "claim_token_mismatch",
    "lease_expired",
)

# Negated media keywords ("sin video", "no render", "without video") must not
# invent a media delivery phase that can never pass for a non-media task.
_NEGATED_MEDIA_BEFORE = re.compile(
    r"\b(?:no|not|ni|sin|without|never|cero)\s+(?:[\w./-]+\s+){0,4}$",
    re.IGNORECASE,
)


def _positive_media_keyword(text: str, keyword: str) -> bool:
    """Match a media keyword as a whole word unless explicitly negated.

    Word boundaries prevent false positives like "media" inside "mediante".
    """
    if not keyword:
        return False
    pattern = re.compile(rf"(?<![\w]){re.escape(keyword)}(?![\w])", re.IGNORECASE)
    for match in pattern.finditer(text):
        prefix = text[max(0, match.start() - 40):match.start()]
        if not _NEGATED_MEDIA_BEFORE.search(prefix):
            return True
    return False


def _task_text(task: dict[str, Any]) -> str:
    parts = [
        str(task.get("title") or ""),
        str(task.get("objective") or ""),
        str(task.get("task_class") or ""),
    ]
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    parts.append(str(payload.get("objective") or payload.get("title") or ""))
    checklist = task.get("checklist") or payload.get("checklist") or []
    if isinstance(checklist, list):
        parts.extend(str(x) for x in checklist)
    return " ".join(parts).lower()


def infer_delivery_phases(task: dict[str, Any]) -> list[str]:
    """Infer phases when payload omits delivery_phases."""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    explicit = payload.get("delivery_phases") or task.get("delivery_phases")
    if isinstance(explicit, list) and explicit:
        out = [str(p).strip().lower() for p in explicit if str(p).strip()]
        return out or list(DEFAULT_PHASE_ORDER)
    text = _task_text(task)
    phases: list[str] = []
    tclass = str(task.get("task_class") or "").lower()
    # Verification/read-only tasks never produce a code commit phase.
    if tclass in {"verification", "read_only", "readonly", "operational"}:
        code_phase = False
    else:
        code_phase = any(k in text for k in _CODE_KEYWORDS) or tclass in {
            "coding",
            "integration",
            "implementation",
            "repair",
            "feature",
        }
    if code_phase:
        phases.append(PHASE_CODE)
    phases.append(PHASE_VERIFY)
    if any(_positive_media_keyword(text, k) for k in _MEDIA_KEYWORDS):
        phases.append(PHASE_MEDIA)
    if any(k in text for k in _PUBLISH_KEYWORDS):
        phases.append(PHASE_PUBLISH)
    # dedupe preserving order
    seen: set[str] = set()
    ordered: list[str] = []
    for p in phases:
        if p not in seen:
            seen.add(p)
            ordered.append(p)
    return ordered or list(DEFAULT_PHASE_ORDER)


def _phase_result(
    phase_id: str,
    *,
    status: str,
    reason: str = "",
    artifacts: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "phase": phase_id,
        "status": status,
        "reason": reason[:500],
        "artifacts": list(artifacts or [])[:50],
    }


def _evidence_blob(evidence: dict[str, Any]) -> str:
    parts = [
        str(evidence.get("notes") or ""),
        str(evidence.get("blocked_reason") or ""),
        str(evidence.get("error") or ""),
        str(evidence.get("receipt_error") or ""),
    ]
    tests = evidence.get("test_results") if isinstance(evidence.get("test_results"), dict) else {}
    parts.append(str(tests.get("stderr") or ""))
    return " ".join(parts).lower()


def is_binding_block(evidence: dict[str, Any]) -> bool:
    blob = _evidence_blob(evidence)
    return any(m in blob for m in _BINDING_BLOCK_MARKERS)


def evaluate_delivery_phases(
    task: dict[str, Any],
    evidence: dict[str, Any],
    *,
    worktree: Path | None = None,
    before_sha: str = "",
) -> dict[str, Any]:
    """Evaluate each phase; never invent artifacts."""
    ev = dict(evidence or {})
    phases = infer_delivery_phases(task)
    results: list[dict[str, Any]] = []

    # --- code ---
    if PHASE_CODE in phases:
        proof = None
        if worktree and before_sha:
            proof = receipts.committed_objective_receipt(worktree, before_sha)
            if not proof.get("ok"):
                proof = receipts.worktree_uncommitted_objective_snapshot(worktree, before_sha)
        elif ev.get("objective_paths") or int(ev.get("objective_files_count") or 0) > 0:
            proof = {
                "ok": True,
                "objective_paths": list(ev.get("objective_paths") or []),
                "objective_files_count": int(ev.get("objective_files_count") or 0),
                "commit_sha": ev.get("commit_sha"),
                "evidence_source": "completion_evidence",
            }
        if proof and proof.get("ok"):
            arts = [str(p) for p in (proof.get("objective_paths") or [])]
            src = str(proof.get("evidence_source") or "")
            uncommitted = "uncommitted" in src or proof.get("uncommitted") is True
            results.append(
                _phase_result(
                    PHASE_CODE,
                    status="passed",
                    reason="committed_objective" if not uncommitted else "uncommitted_objective_preserved",
                    artifacts=arts,
                )
            )
        elif ev.get("read_only_completion"):
            results.append(
                _phase_result(PHASE_CODE, status="skipped", reason="read_only_task")
            )
        else:
            err = ""
            if isinstance(proof, dict):
                err = str(proof.get("error") or "")
            results.append(
                _phase_result(
                    PHASE_CODE,
                    status="failed",
                    reason=err or ev.get("receipt_error") or "no_objective_evidence",
                )
            )

    # --- verify ---
    if PHASE_VERIFY in phases:
        tests = ev.get("test_results") if isinstance(ev.get("test_results"), dict) else {}
        if tests.get("exit_code") is not None:
            ok = tests.get("ok")
            if ok is None:
                ok = int(tests["exit_code"]) == 0
            fail_reason = str(tests.get("reason") or "").lower()
            if ok and fail_reason and any(
                m in fail_reason
                for m in (
                    "coding_task_requires",
                    "no_committed_objective",
                    "bridge",
                    "command_not_allowlisted",
                )
            ):
                ok = False
            if ok:
                results.append(_phase_result(PHASE_VERIFY, status="passed", reason="tests_ok"))
            else:
                results.append(
                    _phase_result(
                        PHASE_VERIFY,
                        status="failed",
                        reason=str(tests.get("reason") or tests.get("stderr") or "tests_failed")[:200],
                    )
                )
        elif ev.get("verification_only") or str(task.get("task_class") or "").lower() == "verification":
            results.append(_phase_result(PHASE_VERIFY, status="skipped", reason="not_applicable"))
        else:
            results.append(_phase_result(PHASE_VERIFY, status="pending", reason="no_test_results"))

    # --- media ---
    if PHASE_MEDIA in phases:
        urls: list[str] = []
        for key in ("media_url", "video_url", "render_url", "studio_url", "artifact_url"):
            val = str(ev.get(key) or "").strip()
            if val.startswith("http"):
                urls.append(val)
        nested = ev.get("media_artifacts")
        if isinstance(nested, list):
            urls.extend(str(u) for u in nested if str(u).startswith("http"))
        if urls:
            results.append(_phase_result(PHASE_MEDIA, status="passed", artifacts=urls))
        else:
            results.append(_phase_result(PHASE_MEDIA, status="pending", reason="no_media_artifact"))

    # --- publish ---
    if PHASE_PUBLISH in phases:
        pub_markers: list[str] = []
        for key in ("pr_url", "merge_request_url", "deploy_sha", "production_sha"):
            val = str(ev.get(key) or "").strip()
            if val:
                pub_markers.append(f"{key}={val[:120]}")
        if ev.get("observed_host_mutation") or ev.get("deployed") is True:
            pub_markers.append("host_mutation_observed")
        if pub_markers:
            results.append(_phase_result(PHASE_PUBLISH, status="passed", artifacts=pub_markers))
        else:
            results.append(_phase_result(PHASE_PUBLISH, status="pending", reason="not_published"))

    passed = [r for r in results if r["status"] == "passed"]
    failed = [r for r in results if r["status"] == "failed"]
    pending = [r for r in results if r["status"] in {"pending", "skipped"}]

    required = [p for p in phases if p in {PHASE_CODE, PHASE_VERIFY}]
    required_results = [r for r in results if r["phase"] in required]
    all_required_passed = bool(required_results) and all(
        r["status"] in {"passed", "skipped"} for r in required_results
    )
    any_passed = bool(passed)
    salvageable = any_passed and not is_binding_block(ev)

    if all_required_passed and not pending:
        recommended = "completed"
    elif salvageable:
        recommended = "partial"
    elif any_passed and not any(r["status"] == "failed" and r["phase"] == PHASE_CODE for r in results):
        recommended = "partial"
    elif any_passed:
        recommended = "failed"
    else:
        recommended = "failed"

    if is_binding_block(ev):
        recommended = "blocked" if str(ev.get("blocked_reason") or "") else "failed"

    return {
        "phases": results,
        "phases_requested": phases,
        "passed_count": len(passed),
        "failed_count": len(failed),
        "pending_count": len(pending),
        "salvageable": salvageable,
        "recommended_terminal": recommended,
        "summary": (
            f"{len(passed)} passed, {len(failed)} failed, {len(pending)} pending "
            f"of {len(results)} evaluated"
        ),
    }


def merge_phased_evidence(
    task: dict[str, Any],
    evidence: dict[str, Any],
    *,
    worktree: Path | None = None,
    before_sha: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    report = evaluate_delivery_phases(task, evidence, worktree=worktree, before_sha=before_sha)
    ev = {
        **evidence,
        "phased_delivery": report,
        "delivery_phases": report.get("phases_requested"),
    }
    code_phase = next((p for p in report["phases"] if p["phase"] == PHASE_CODE and p["status"] == "passed"), None)
    if code_phase and code_phase.get("artifacts"):
        if not ev.get("objective_paths"):
            ev["objective_paths"] = code_phase["artifacts"]
            ev["objective_files_count"] = len(code_phase["artifacts"])
    return ev, report


def resolve_terminal_on_executor_failure(
    task: dict[str, Any],
    evidence: dict[str, Any],
    *,
    requested_status: str,
    worktree: Path | None = None,
    before_sha: str = "",
) -> tuple[str, dict[str, Any]]:
    """Map failed/blocked completion attempts to partial when work is salvageable."""
    ev, report = merge_phased_evidence(task, evidence, worktree=worktree, before_sha=before_sha)
    req = (requested_status or "failed").strip().lower()
    rec = str(report.get("recommended_terminal") or "failed").lower()

    if is_binding_block(ev):
        return req if req in {"blocked", "failed"} else "blocked", ev

    if req == "completed" and rec == "partial":
        return "partial", ev
    if req in {"failed", "blocked"} and rec == "partial":
        return "partial", ev
    if req == "completed" and rec == "completed":
        return "completed", ev
    return req, ev


def apply_before_completed_gate(
    task: dict[str, Any],
    evidence: dict[str, Any],
    *,
    worktree: Path | None = None,
    before_sha: str = "",
    receipt_error: str | None = None,
) -> tuple[str | None, dict[str, Any]]:
    """When commit receipt fails, return partial status instead of aborting if phases allow."""
    ev = dict(evidence or {})
    if receipt_error:
        ev["receipt_error"] = receipt_error
    ev, report = merge_phased_evidence(task, ev, worktree=worktree, before_sha=before_sha)
    rec = str(report.get("recommended_terminal") or "")
    if rec == "partial" and report.get("salvageable"):
        return "partial", ev
    if rec == "completed":
        return None, ev
    return None, ev