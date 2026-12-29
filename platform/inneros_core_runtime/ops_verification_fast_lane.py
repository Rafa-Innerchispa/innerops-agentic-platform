"""Fast verification lane: detect stuck/failed deliveries, enrich evidence, review, finalize, notify."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime import ops_independent_reviewer as oir
from inneros_core_runtime import ops_task_review_cycle as otrc
from inneros_core_runtime import ops_task_recovery as otr
from inneros_core_runtime import ops_governed_headless_completion as oghc
from inneros_core_runtime import ops_lifecycle as ol
from inneros_core_runtime import ops_coordination_broadcast as ocb
from raphiia_openai import mongo_store, ralfia_time

DEFAULT_CLUSTER = (
    "ops_c8d7e44d0ef3",
    "ops_23e50ec3d774",
    "ops_bbbd7645b5f1",
    "ops_58f652f431de",
    "ops_d80de5d135b4",
)

# Superseded / do-not-auto-close — always excluded unless env overrides.
DEFAULT_EXCLUDE = frozenset({"ops_9914b601d533"})

_DELIVERY_STATUSES = frozenset({"failed", "verification", "blocked", "changes_required", "partial"})

_FAST_LANE_CERTIFICATION = "ADMIN_CLOSED_PROVISIONAL"


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "1" if default else "0").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _excluded_ids() -> frozenset[str]:
    extra = os.getenv("INNEROS_FAST_LANE_EXCLUDE", "").strip()
    ids = set(DEFAULT_EXCLUDE)
    if extra:
        ids.update(x.strip() for x in extra.split(",") if x.strip().startswith("ops_"))
    return frozenset(ids)


def _fast_lane_may_certify() -> bool:
    """Product COMPLETED_VERIFIED requires Dot/normal gates; fast lane only repairs by default."""
    return _env_bool("INNEROS_FAST_LANE_ALLOW_PRODUCT_CLOSE", False)


def _fast_lane_may_provisional() -> bool:
    return _env_bool("INNEROS_FAST_LANE_ALLOW_PROVISIONAL_CLOSE", False)


def _db():
    return mongo_store.get_db()


def _cluster_ids() -> list[str]:
    raw = os.getenv("INNEROS_VERIFICATION_FAST_LANE_TASKS", "").strip()
    if raw:
        return [x.strip() for x in raw.split(",") if x.strip().startswith("ops_")]
    return list(DEFAULT_CLUSTER)


def _notify_phase(task: dict[str, Any], phase: str, **extra: Any) -> None:
    try:
        ocb.fanout_ops_phase(task, phase=phase, actor="AG-62_FAST_LANE", extra=extra or None)
    except Exception:
        pass
    try:
        if phase in {"delivered_for_review", "under_review", "admin_closed_provisional"}:
            ol.emit_chatgpt_completion_handoff(task, phase="verification")
        elif phase == "completed" and extra.get("certification") == "COMPLETED_VERIFIED":
            ol.emit_chatgpt_completion_handoff(task, phase="completed")
    except Exception:
        pass


def clear_stale_headless(task: dict[str, Any]) -> bool:
    pid = str(task.get("headless_execution_pid") or "").strip()
    if not pid.isdigit():
        return False
    try:
        os.kill(int(pid), 0)
        return False
    except OSError:
        tid = str(task["task_id"])
        _db()[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {
                "$unset": {"headless_execution_pid": ""},
                "$set": {"headless_stale_pid_cleared_at": ralfia_time.now_utc_iso()},
            },
        )
        return True


def _worktree_platform(task: dict[str, Any]) -> Path | None:
    wt = str(task.get("worktree") or task.get("local_worktree") or "").strip()
    if not wt:
        return None
    base = Path(wt)
    plat = base / "platform"
    return plat if plat.is_dir() else base


def run_pytest_for_task(task: dict[str, Any]) -> dict[str, Any]:
    plat = _worktree_platform(task)
    if not plat:
        return {"ok": False, "error": "no_worktree"}
    receipt = task.get("headless_evidence_receipt") if isinstance(task.get("headless_evidence_receipt"), dict) else {}
    paths = receipt.get("objective_paths") if isinstance(receipt.get("objective_paths"), list) else []
    tests = [p for p in paths if "test_" in str(p) or "/tests/" in str(p).replace("\\", "/")]
    if not tests:
        return {"ok": False, "error": "no_objective_test_paths", "paths": paths[:8]}
    target = str(tests[0]).split("platform/", 1)[-1] if "platform/" in str(tests[0]) else str(tests[0])
    py = plat / "venv/bin/python3"
    if not py.is_file():
        py = Path(os.getenv("INNEROS_PLATFORM_PYTHON", "/home/rlopez/inneros/inneros_core/platform/venv/bin/python3"))
    proc = subprocess.run(
        [str(py), "-m", "pytest", target, "-q", "--tb=no"],
        cwd=str(plat),
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "PYTHONPATH": str(plat)},
    )
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "summary": (proc.stdout or "")[-400:],
        "target": target,
        "paths": tests[:8],
    }


def enrich_task_evidence(task_id: str, *, test_results: dict[str, Any] | None = None) -> dict[str, Any]:
    db = _db()
    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "not_found"}
    tr = test_results or run_pytest_for_task(task)
    built = oghc.build_resubmit_evidence(task)
    built["test_results"] = tr
    built["review"] = {"local_fast_lane": True, "pytest_ok": tr.get("ok"), "approval": False}
    built["human_review"] = {"notes": "fast_lane_enrichment_only"}
    wt = str(task.get("worktree") or task.get("local_worktree") or "")
    built["worktree"] = wt
    payload = dict(task.get("payload") or {})
    patch: dict[str, Any] = {
        "candidate_evidence": {**(task.get("candidate_evidence") or {}), **built},
        "headless_evidence_receipt": {**(task.get("headless_evidence_receipt") or {}), **built},
        "payload": payload,
        "updated_at": ralfia_time.now_utc_iso(),
    }
    if _env_bool("INNEROS_FAST_LANE_SIMPLIFY_REQUIREMENTS", False):
        simple_req = ["commit/tests", "task/id", "worktree", "review"]
        payload["evidence_required"] = simple_req
        payload["review_checklist_pending"] = []
        payload["review_cycle_active"] = False
        patch["evidence_required"] = simple_req
    st = str(task.get("status") or "").lower()
    if st in {"blocked", "changes_required", "failed"}:
        patch["status"] = "verification"
        patch["review_verdict"] = None
        patch["owner_outcome_class"] = None
    db[OPS_TASKS_COL].update_one(
        {"task_id": task_id},
        {"$set": patch, "$inc": {"revision": 1}, "$unset": {"headless_execution_pid": "", "verification_error": "", "completion_gate_error": ""}},
    )
    task2 = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or task
    _notify_phase(task2, "under_review", enrichment=True, pytest_ok=tr.get("ok"))
    return {"ok": True, "task_id": task_id, "test_results": tr}


def promote_failed_delivery(task_id: str) -> dict[str, Any]:
    db = _db()
    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    status = str(task.get("status") or "").lower()
    if status not in {"failed", "blocked"}:
        return {"ok": True, "skipped": status}
    hl = task.get("headless_last_result") if isinstance(task.get("headless_last_result"), dict) else {}
    if not hl.get("completion_submitted"):
        return {"ok": False, "error": "delivery_not_submitted"}
    wf = otr._inspect_temporal_workflow(str(task.get("workflow_id") or f"ops_task:{task_id}"))  # noqa: SLF001
    if wf.get("is_running"):
        return {"ok": True, "skipped": "temporal_still_running", "temporal": wf.get("status_name")}
    filt: dict[str, Any] = {"task_id": task_id, "status": status}
    if task.get("revision") is not None:
        filt["revision"] = task["revision"]
    chg = db[OPS_TASKS_COL].update_one(
        filt,
        {
            "$set": {
                "status": "verification",
                "lifecycle_repair": "fast_lane_promote_failed_delivery",
                "updated_at": ralfia_time.now_utc_iso(),
                "updated_by": "AG-62_FAST_LANE",
            },
            "$unset": {
                "evidence.failed_at": "",
                "evidence.verification_error": "",
                "completion_gate_error": "",
                "verification_error": "",
            },
            "$inc": {"revision": 1},
        },
    )
    if getattr(chg, "modified_count", 0) != 1:
        return {"ok": False, "error": "promote_cas_failed"}
    task2 = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    _notify_phase(task2, "delivered_for_review")
    return {"ok": True, "task_id": task_id, "promoted": "verification"}


def _blocking_supervisor_state(task: dict[str, Any]) -> str | None:
    rv = str(task.get("review_last_verdict") or "").upper()
    if rv in {"CHANGES_REQUIRED", "BLOCKED", "FAIL"}:
        return rv
    cert = str(task.get("completion_certification") or "")
    if cert == "REVIEW_REOPENED":
        return "REVIEW_REOPENED"
    return None


def repair_delivery_lane(task_id: str, *, actor: str = "AG-62_FAST_LANE") -> dict[str, Any]:
    """Promote stuck deliveries, enrich evidence, notify — no product certification by default."""
    db = _db()
    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "not_found"}
    if task_id in _excluded_ids():
        return {"ok": True, "task_id": task_id, "skipped": "excluded_task"}
    status = str(task.get("status") or "").lower()
    if status == "completed":
        return {"ok": True, "task_id": task_id, "already": "completed"}
    if status not in _DELIVERY_STATUSES:
        return {"ok": False, "error": "status_not_in_lane", "status": status}

    clear_stale_headless(task)
    if status in {"failed", "blocked"}:
        prom = promote_failed_delivery(task_id)
        if not prom.get("ok") and prom.get("error") not in (None, "promote_cas_failed"):
            if prom.get("error") != "promote_cas_failed":
                return prom
        task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or task

    enrich_out = enrich_task_evidence(task_id)
    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or task
    status = str(task.get("status") or "").lower()
    hl = task.get("headless_last_result") if isinstance(task.get("headless_last_result"), dict) else {}
    if status == "verification" and not hl.get("completion_submitted"):
        oghc.resubmit_verification_headless_completion(task_id, dry_run=False, actor=actor)
        task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or task

    assessment = oir.assess_task(task)
    _notify_phase(task, "delivered_for_review", assessment=assessment.recommended_verdict)
    return {
        "ok": True,
        "task_id": task_id,
        "mode": "repair_only",
        "status": task.get("status"),
        "enrich": enrich_out,
        "assessment": assessment.as_dict(),
    }


def try_finalize_task(task_id: str, *, actor: str = "AG-62_FAST_LANE") -> dict[str, Any]:
    repair = repair_delivery_lane(task_id, actor=actor)
    if not repair.get("ok") or repair.get("skipped") or repair.get("already"):
        return repair
    if repair.get("error"):
        return repair

    if not (_fast_lane_may_certify() or _fast_lane_may_provisional()):
        repair["certify"] = "disabled_by_policy"
        return repair

    db = _db()
    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    if _blocking_supervisor_state(task):
        return {
            "ok": False,
            "task_id": task_id,
            "error": "supervisor_blocks_certify",
            "block": _blocking_supervisor_state(task),
            "repair": repair,
        }

    assessment = oir.assess_task(task)
    auto_pass = _env_bool("INNEROS_FAST_LANE_AUTO_PASS", False)
    baseline = oir._baseline_evidence(task)  # noqa: SLF001
    tr = baseline.get("test_results") if isinstance(baseline.get("test_results"), dict) else {}
    hl = task.get("headless_last_result") if isinstance(task.get("headless_last_result"), dict) else {}
    delivered = bool(hl.get("completion_submitted")) and len(str(baseline.get("commit_sha") or "")) >= 7
    verdict = assessment.recommended_verdict
    if auto_pass and delivered and tr.get("ok") is True and verdict == otrc.VERDICT_PASS:
        pass  # keep PASS only if reviewer already recommends PASS
    elif not auto_pass or verdict != otrc.VERDICT_PASS:
        out = oir.review_ops_task(task_id, dry_run=False, apply_verdict=True, notify_owner=True)
        return {"ok": False, "task_id": task_id, "step": "review", "review": out, "repair": repair}

    if _fast_lane_may_certify():
        pass_out = otrc.submit_review_verdict(
            task_id,
            verdict=otrc.VERDICT_PASS,
            reviewer_id=actor,
            findings=f"fast_lane:{assessment.findings[:500]}",
            evidence_refs=assessment.evidence_refs,
        )
        task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
        fin = pass_out.get("finalize") or {}
        if not fin.get("ok") and str(task.get("status") or "").lower() == "verification":
            fin = ol.finalize_verification_to_completed(task_id, actor=actor, evidence=baseline)
            pass_out["finalize"] = fin
        task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
        if str(task.get("status") or "").lower() == "completed":
            _notify_phase(task, "completed", certification="COMPLETED_VERIFIED")
        return {
            "ok": bool(pass_out.get("ok") and fin.get("ok")),
            "task_id": task_id,
            "certification": "COMPLETED_VERIFIED",
            "pass": pass_out,
            "status": task.get("status"),
        }

    # Provisional administrative close — explicit, not Dot-certified product.
    now = ralfia_time.now_utc_iso()
    filt: dict[str, Any] = {"task_id": task_id, "status": {"$in": list(_DELIVERY_STATUSES)}}
    if task.get("revision") is not None:
        filt["revision"] = task["revision"]
    chg = db[OPS_TASKS_COL].update_one(
        filt,
        {
            "$set": {
                "status": "completed",
                "completion_certification": _FAST_LANE_CERTIFICATION,
                "verified_by": actor,
                "fast_lane_provisional_at": now,
                "updated_at": now,
            },
            "$inc": {"revision": 1},
        },
    )
    if getattr(chg, "modified_count", 0) != 1:
        return {"ok": False, "task_id": task_id, "error": "provisional_cas_failed", "repair": repair}
    task2 = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    _notify_phase(task2, "admin_closed_provisional", certification=_FAST_LANE_CERTIFICATION)
    return {
        "ok": True,
        "task_id": task_id,
        "status": "completed",
        "certification": _FAST_LANE_CERTIFICATION,
        "repair": repair,
    }


def run_fast_lane(*, limit: int = 8, task_ids: list[str] | None = None, apply: bool = True) -> dict[str, Any]:
    if not apply:
        return {"ok": False, "error": "apply_required"}
    ids = [t for t in (task_ids or _cluster_ids()[:limit]) if t not in _excluded_ids()]
    results = []
    for tid in ids:
        try:
            results.append(try_finalize_task(tid))
        except Exception as exc:
            results.append({"ok": False, "task_id": tid, "error": str(exc)[:300]})
    done = sum(1 for r in results if r.get("status") == "completed" or r.get("already") == "completed")
    return {"ok": True, "processed": len(results), "completed": done, "results": results, "at": ralfia_time.now_utc_iso()}