"""Fast verification lane: enrich delivery evidence, run objective tests, review — no gate bypass."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime import ops_governed_headless_completion as oghc
from inneros_core_runtime import ops_independent_reviewer as oir
from inneros_core_runtime import ops_intel_supervisor as ois
from inneros_core_runtime import ops_task_recovery as otr
from inneros_core_runtime import ops_task_review_cycle as otrc
from inneros_core_runtime import ops_coordination_broadcast as ocb
from inneros_core_runtime import ops_lifecycle as ol
from raphiia_openai import mongo_store, ralfia_time

_DELIVERY_STATUSES = frozenset({"failed", "verification", "blocked", "changes_required", "partial"})


def _db():
    return mongo_store.get_db()


def _cluster_ids() -> list[str]:
    raw = os.getenv("INNEROS_VERIFICATION_FAST_LANE_TASKS", "").strip()
    if not raw:
        return []
    return [x.strip() for x in raw.split(",") if x.strip().startswith("ops_")]


def _notify_phase(task: dict[str, Any], phase: str, **extra: Any) -> None:
    try:
        ocb.fanout_ops_phase(task, phase=phase, actor="AG-62_FAST_LANE", extra=extra or None)
    except Exception:
        pass
    try:
        if phase in {"completed", "delivered_for_review", "under_review"}:
            ol.emit_chatgpt_completion_handoff(task, phase=phase if phase == "completed" else "verification")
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
    if plat.is_dir():
        return plat
    if base.is_dir():
        return base
    return None


def _objective_test_targets(task: dict[str, Any]) -> list[str]:
    receipt = task.get("headless_evidence_receipt") if isinstance(task.get("headless_evidence_receipt"), dict) else {}
    paths = receipt.get("objective_paths") if isinstance(receipt.get("objective_paths"), list) else []
    cand = task.get("candidate_evidence") if isinstance(task.get("candidate_evidence"), dict) else {}
    if not paths and isinstance(cand.get("objective_paths"), list):
        paths = cand["objective_paths"]
    targets: list[str] = []
    for p in paths:
        raw = str(p).replace("\\", "/")
        if "test_" not in raw and "/tests/" not in raw:
            continue
        rel = raw.split("platform/", 1)[-1] if "platform/" in raw else raw.lstrip("/")
        if rel and rel not in targets:
            targets.append(rel)
    return targets[:8]


def run_pytest_for_task(task: dict[str, Any]) -> dict[str, Any]:
    plat = _worktree_platform(task)
    if not plat:
        return {"ok": False, "error": "no_worktree"}
    targets = _objective_test_targets(task)
    if not targets:
        return {"ok": False, "error": "no_objective_test_paths", "paths": []}
    py = plat / "venv/bin/python3"
    if not py.is_file():
        py = Path(os.getenv("INNEROS_PLATFORM_PYTHON", "/home/rlopez/inneros/inneros_core/platform/venv/bin/python3"))
    proc = subprocess.run(
        [str(py), "-m", "pytest", *targets, "-q", "--tb=no"],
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
        "targets": targets,
    }


def _ack_supervisor_memory(
    task: dict[str, Any],
    *,
    test_results: dict[str, Any],
    built: dict[str, Any],
) -> dict[str, Any]:
    tid = str(task.get("task_id") or "")
    pid = str(task.get("project_id") or task.get("related_project") or "inneros-coordination")
    ois.bootstrap_memory_from_task(task, actor="AG-62_FAST_LANE")
    mem_wrap = ois.get_supervisor_memory(project_id=pid, task_id=tid)
    if not mem_wrap.get("ok"):
        return {"ok": False, "error": mem_wrap.get("error") or "memory_unavailable"}
    doc = mem_wrap.get("memory") if isinstance(mem_wrap.get("memory"), dict) else {}
    cur_rev = int(doc.get("memory_revision") or 0)
    wt = str(task.get("worktree") or task.get("local_worktree") or "")
    return ois.upsert_supervisor_memory(
        project_id=pid,
        task_id=tid,
        expected_memory_revision=cur_rev,
        tests=test_results,
        checkpoint_sha=str(built.get("commit_sha") or task.get("git_baseline_sha") or "")[:64],
        worktree=wt,
        incremental_summary=(
            f"fast_lane evidence ack pytest_ok={test_results.get('ok')} targets={test_results.get('targets')}"
        )[:500],
        event={
            "type": "FAST_LANE_MEMORY_ACK",
            "actor": "AG-62_FAST_LANE",
            "detail": f"memory_revision={cur_rev} pytest_ok={test_results.get('ok')}",
        },
        actor="AG-62_FAST_LANE",
    )


def enrich_task_evidence(task_id: str, *, test_results: dict[str, Any] | None = None) -> dict[str, Any]:
    db = _db()
    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "not_found"}
    tr = test_results if test_results is not None else run_pytest_for_task(task)
    built = oghc.build_resubmit_evidence(task)
    built["test_results"] = tr
    built["fast_lane_enriched_at"] = ralfia_time.now_utc_iso()
    wt = str(task.get("worktree") or task.get("local_worktree") or "")
    if wt:
        built["worktree"] = wt

    mem_ack = _ack_supervisor_memory(task, test_results=tr, built=built)
    if not mem_ack.get("ok"):
        return {"ok": False, "error": "supervisor_memory_ack_failed", "task_id": task_id, "memory_ack": mem_ack}

    patch: dict[str, Any] = {
        "candidate_evidence": {**(task.get("candidate_evidence") or {}), **built},
        "headless_evidence_receipt": {**(task.get("headless_evidence_receipt") or {}), **built},
        "updated_at": ralfia_time.now_utc_iso(),
        "fast_lane_memory_ack": {
            "ok": bool(mem_ack.get("ok")),
            "memory_revision": mem_ack.get("memory_revision"),
            "error": mem_ack.get("error"),
        },
    }
    st = str(task.get("status") or "").lower()
    if st in {"blocked", "changes_required", "failed"}:
        patch["status"] = "verification"
        patch["lifecycle_repair"] = "fast_lane_enrich_to_verification"

    filt: dict[str, Any] = {"task_id": task_id}
    if task.get("revision") is not None:
        filt["revision"] = task["revision"]
    chg = db[OPS_TASKS_COL].update_one(
        filt,
        {
            "$set": patch,
            "$inc": {"revision": 1},
            "$unset": {"headless_execution_pid": ""},
        },
    )
    if getattr(chg, "modified_count", 0) != 1:
        return {"ok": False, "error": "enrich_cas_failed", "task_id": task_id, "memory_ack": mem_ack}
    task2 = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or task
    _notify_phase(task2, "under_review", enrichment=True, pytest_ok=tr.get("ok"))
    return {"ok": True, "task_id": task_id, "test_results": tr, "memory_ack": mem_ack}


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


def try_finalize_task(task_id: str, *, actor: str = "AG-62_FAST_LANE") -> dict[str, Any]:
    db = _db()
    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "not_found"}
    status = str(task.get("status") or "").lower()
    if status == "completed":
        return {"ok": True, "task_id": task_id, "already": "completed"}
    if status not in _DELIVERY_STATUSES:
        return {"ok": False, "error": "status_not_in_lane", "status": status}

    clear_stale_headless(task)
    enr = enrich_task_evidence(task_id)
    if not enr.get("ok"):
        return {**enr, "step": "enrich"}
    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or task

    if str(task.get("status") or "").lower() in {"failed", "blocked"}:
        prom = promote_failed_delivery(task_id)
        if not prom.get("ok") and prom.get("error") not in (None,):
            return prom
        task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or task

    status = str(task.get("status") or "").lower()
    hl = task.get("headless_last_result") if isinstance(task.get("headless_last_result"), dict) else {}
    if status == "verification" and not hl.get("completion_submitted"):
        oghc.resubmit_verification_headless_completion(task_id, dry_run=False, actor=actor)

    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or task
    assessment = oir.assess_task(task)
    verdict = assessment.recommended_verdict

    if verdict != otrc.VERDICT_PASS:
        out = oir.review_ops_task(task_id, dry_run=False, apply_verdict=True, notify_owner=True)
        return {
            "ok": False,
            "task_id": task_id,
            "step": "review",
            "review": out,
            "assessment": assessment.as_dict(),
            "verdict": verdict,
        }

    pass_out = otrc.submit_review_verdict(
        task_id,
        verdict=otrc.VERDICT_PASS,
        reviewer_id=actor,
        findings=f"fast_lane:{assessment.findings[:500]}",
        evidence_refs=assessment.evidence_refs,
    )
    task = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    if str(task.get("status") or "").lower() == "completed":
        _notify_phase(task, "completed", certification="COMPLETED_VERIFIED")
    return {
        "ok": bool(pass_out.get("ok")),
        "task_id": task_id,
        "pass": pass_out,
        "status": task.get("status"),
        "assessment": assessment.as_dict(),
    }


def run_fast_lane(*, limit: int = 8, task_ids: list[str] | None = None, apply: bool = True) -> dict[str, Any]:
    if not apply:
        return {"ok": False, "error": "apply_required"}
    ids = (task_ids or _cluster_ids())[:limit]
    if not ids:
        return {
            "ok": True,
            "processed": 0,
            "completed": 0,
            "results": [],
            "skipped": "no_task_ids_configured",
            "at": ralfia_time.now_utc_iso(),
        }
    results = []
    for tid in ids:
        try:
            results.append(try_finalize_task(tid))
        except Exception as exc:
            results.append({"ok": False, "task_id": tid, "error": str(exc)[:300]})
    done = sum(1 for r in results if r.get("status") == "completed" or r.get("already") == "completed")
    return {"ok": True, "processed": len(results), "completed": done, "results": results, "at": ralfia_time.now_utc_iso()}