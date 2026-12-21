"""Deterministic OPS evaluations: rubrics, trajectory checks, fault-injection helpers.

Pydantic AI Evals is not bundled (optional future integration under Apache-2.0 core).
This module provides license-safe, offline scoring used by the semantic supervisor and
the durable review loop without extra API spend.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

RUBRICS: dict[str, dict[str, Any]] = {
    "coding": {
        "required_keys": ["test_results", "commit_sha", "objective_files_count"],
        "min_objective_files": 1,
        "tests_must_pass": True,
        "prohibit_synthetic_cert": True,
    },
    "read_only": {
        "required_keys": [],
        "tests_must_pass": False,
        "prohibit_synthetic_cert": True,
    },
    "audit": {
        "required_keys": ["summary"],
        "tests_must_pass": False,
        "prohibit_synthetic_cert": True,
    },
    "coordination": {
        "required_keys": ["checkpoint_body"],
        "tests_must_pass": False,
        "prohibit_synthetic_cert": True,
    },
}

_SYNTHETIC = frozenset({"SYNTHETIC_CANARY_PASS", "BOUNDED_CANARY_PASS", "CANARY_TEXT_ONLY"})


def rubric_for_task_class(task_class: str) -> dict[str, Any]:
    key = (task_class or "coding").strip().lower()
    return dict(RUBRICS.get(key) or RUBRICS["coding"])


def _trajectory_hash(evidence: dict[str, Any]) -> str:
    blob = json.dumps(
        {
            "commit_sha": evidence.get("commit_sha"),
            "files_count": evidence.get("files_count"),
            "objective_files_count": evidence.get("objective_files_count"),
            "test_exit": (evidence.get("test_results") or {}).get("exit_code"),
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def score_evidence_against_rubric(
    *,
    task_id: str,
    task_class: str,
    evidence: dict[str, Any],
    rubric: dict[str, Any],
) -> dict[str, Any]:
    reasons: list[str] = []
    scores: dict[str, bool] = {}
    ev = dict(evidence or {})
    rb = dict(rubric or rubric_for_task_class(task_class))

    for key in rb.get("required_keys") or []:
        ok = key in ev and ev.get(key) not in (None, "", [], {})
        scores[f"has_{key}"] = ok
        if not ok:
            reasons.append(f"missing_required:{key}")

    tests = ev.get("test_results") if isinstance(ev.get("test_results"), dict) else {}
    if rb.get("tests_must_pass"):
        tok = tests.get("ok") is True and int(tests.get("exit_code") or 0) == 0
        scores["tests_pass"] = tok
        if not tok:
            reasons.append("tests_not_passing")

    min_obj = int(rb.get("min_objective_files") or 0)
    if min_obj:
        obj = int(ev.get("objective_files_count") or ev.get("files_count") or 0)
        scores["objective_files"] = obj >= min_obj
        if obj < min_obj:
            reasons.append(f"objective_files_count:{obj}_lt_{min_obj}")

    cert = str(ev.get("certification") or ev.get("result") or "").upper()
    if rb.get("prohibit_synthetic_cert") and cert in _SYNTHETIC:
        scores["not_synthetic"] = False
        reasons.append("synthetic_certification")
    else:
        scores["not_synthetic"] = True

    receipt_files = int(ev.get("files_count") or 0)
    objective_files = int(ev.get("objective_files_count") or 0)
    if objective_files > 0 and receipt_files == 0:
        reasons.append("files_count_mismatch_receipt_vs_objective")
        scores["files_count_consistent"] = False
    else:
        scores["files_count_consistent"] = True

    traj = ev.get("trajectory_id") or _trajectory_hash(ev)
    scores["trajectory_recorded"] = bool(traj)
    return {
        "ok": not reasons,
        "reasons": reasons,
        "scores": scores,
        "trajectory_ok": scores.get("trajectory_recorded", True),
        "trajectory_id": traj,
        "task_id": task_id,
    }


def deterministic_verdict(
    *,
    task_class: str,
    evidence: dict[str, Any],
    reasons: list[str],
    trajectory_ok: bool,
) -> dict[str, Any]:
    if reasons:
        return {"verdict": "CHANGES_REQUIRED"}
    rb = rubric_for_task_class(task_class)
    scored = score_evidence_against_rubric(
        task_id=str(evidence.get("task_id") or ""),
        task_class=task_class,
        evidence=evidence,
        rubric=rb,
    )
    if scored.get("reasons"):
        return {"verdict": "CHANGES_REQUIRED"}
    if not trajectory_ok:
        return {"verdict": "CHANGES_REQUIRED"}
    return {"verdict": "PASS"}


def deterministic_supervisor_review(
    task_id: str,
    task_class: str,
    evidence: dict[str, Any],
    *,
    rubric: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rb = rubric or rubric_for_task_class(task_class)
    scored = score_evidence_against_rubric(
        task_id=task_id,
        task_class=task_class,
        evidence=evidence,
        rubric=rb,
    )
    verdict = "PASS" if scored.get("ok") else "CHANGES_REQUIRED"
    return {
        "ok": True,
        "verdict": verdict,
        "reasons": scored.get("reasons") or [],
        "rubric": {**rb, "scores": scored.get("scores")},
        "model_effective": "deterministic_rubric",
        "provider_effective": "inneros",
        "inference_cost_usd": 0.0,
        "trajectory_id": scored.get("trajectory_id"),
    }


def fault_injection_case(name: str) -> dict[str, Any]:
    """Named regression fixtures for review-loop tests (no live side effects)."""
    cases = {
        "double_claim": {"error": "task_already_leased", "recoverable": True},
        "expired_authorization": {"error": "authorization_expired", "recoverable": False},
        "mongo_temporal_drift": {"mongo_status": "completed", "temporal_status": "running"},
        "false_pass": {"verdict": "PASS", "reasons": ["files_count_mismatch_receipt_vs_objective"]},
        "missing_evidence": {"verdict": "CHANGES_REQUIRED", "reasons": ["missing_required:commit_sha"]},
    }
    return dict(cases.get(name) or {"error": "unknown_fault"})