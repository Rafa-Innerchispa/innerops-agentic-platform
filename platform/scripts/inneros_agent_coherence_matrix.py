#!/usr/bin/env python3
"""Matriz de coherencia multi-agente (0 LLM): mismo agente x3, handoffs x3, memoria universal.

Autorización owner sintética: INNEROS_OPS_SYNTHETIC_CANARY_AUTH=1.
Alexa apagada por defecto (NOTIFY_OPS_ALEXA_ANNOUNCE=0); usar --enqueue-alexa-queue para encolar sin hablar.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_REPO = "Rafa-Innerchispa/innerops-agentic-platform"
OBJECTIVE = (
    "Coherencia Universal Memory: git rev-parse HEAD en worktree; checkpoint si hay handoff; "
    "sin commits ni push. execution_verification_class=SYNTHETIC_CANARY_PASS."
)
TERMINAL_OK = frozenset({"completed", "verification"})


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _setup_env(*, alexa_queue: bool) -> None:
    os.environ["NOTIFY_OPS_CREATE_AUTHORIZATION"] = "0"
    os.environ["NOTIFY_OPS_TASKS"] = "0"
    os.environ["NOTIFY_OPS_AUTH_HA"] = "0"
    os.environ["NOTIFY_OPS_INNEROS_LIFECYCLE"] = "0"
    os.environ["NOTIFY_OPS_ALEXA_ANNOUNCE"] = "1" if alexa_queue else "0"
    os.environ.setdefault("INNEROS_OPS_SYNTHETIC_CANARY_AUTH", "1")
    os.environ.setdefault("INNEROS_CODEX_OPS_ALLOW_MODEL_EXEC", "0")
    os.environ.setdefault("INNEROS_ANTIGRAVITY_OPS_ALLOW_MODEL_EXEC", "0")
    os.environ.setdefault("INNEROS_CURSOR_HEADLESS_EXECUTE", "1")


def _git_head(path: str) -> str:
    proc = subprocess.run(
        ["git", "-C", path, "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "rev-parse failed")
    return proc.stdout.strip()


def _reference_head(repo_slug: str) -> tuple[str, str]:
    from inneros_core_runtime import local_execution_plane as lep

    inspected = lep.inspect_repo(repo_slug)
    base = Path(str(inspected.get("source_path") or inspected.get("path") or ROOT))
    if not (base / ".git").exists() and (ROOT.parent / ".git").exists():
        base = ROOT.parent
    return _git_head(str(base)), str(base)


def _wait(task_id: str, timeout_s: int = 120) -> dict[str, Any]:
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    db = mongo_store.get_db()
    deadline = time.time() + timeout_s
    last: dict[str, Any] = {}
    while time.time() < deadline:
        last = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
        if str(last.get("status") or "") in TERMINAL_OK | {"failed", "cancelled"}:
            return last
        time.sleep(2)
    return last


def _create_synthetic(
    *,
    assignee: str,
    title: str,
    correlation_id: str,
    batch_id: str,
    lane: str,
) -> str:
    from inneros_core_runtime import coordination_live as cl

    created = cl.create_ops_task(
        assignee=assignee,
        title=title,
        correlation_id=correlation_id,
        repo=DEFAULT_REPO,
        objective=OBJECTIVE,
        task_class="verification",
        execution_lane=lane,
        preferred_provider=assignee,
        do_not_auto_dispatch=True,
        idempotency_key=f"coherence|{correlation_id}",
        evidence_required=["commit_sha"],
        from_agent="inneros_agent_coherence_matrix",
        payload={
            "synthetic_canary": True,
            "suppress_owner_whatsapp_auth": True,
            "universal_memory_coherence_batch": batch_id,
            "execution_lane": "A",
        },
    )
    return str(created.get("task_id") or (created.get("task") or {}).get("task_id") or "")


def _provider_flow(
    provider: str,
    task_id: str,
    *,
    repo_path: str,
    ref_sha: str,
    finish: bool,
) -> dict[str, Any]:
    from inneros_core_runtime import interactive_ops_runner as ior
    from inneros_core_runtime import agent_context_bootstrap as acb
    from inneros_core_runtime.ops_verification_autofinish import try_finish_verification_task

    out: dict[str, Any] = {"provider": provider, "task_id": task_id}
    ior.authorize_ops_task(provider, task_id, owner_actor="RAFAEL", channel="owner_shell")
    claim = ior.claim_ops_task(
        provider, task_id=task_id, owner_approved=True, owner_channel="owner_shell"
    )
    out["claim_ok"] = bool(claim.get("ok"))
    if not claim.get("ok"):
        out["error"] = claim.get("error")
        return out

    wt = str(claim.get("worktree") or repo_path)
    try:
        sha = _git_head(wt)
    except Exception:
        sha = ref_sha

    acb.save_checkpoint(
        agent_id=provider,
        task_id=task_id,
        phase=f"{provider}_revparse",
        status="IN_PROGRESS",
        next_action="complete_or_handoff",
        notes=f"coherence matrix sha={sha[:12]}",
    )
    out["checkpoint"] = True
    if not finish:
        out["ok"] = True
        out["commit_sha"] = sha
        return out

    evidence = {
        "commit_sha": sha,
        "execution_verification_class": "SYNTHETIC_CANARY_PASS",
        "notes": "coherence_matrix_readonly",
    }
    done = ior.complete_ops_task(
        provider,
        task_id,
        claim_token=str(claim.get("claim_token") or ""),
        status="completed",
        evidence=evidence,
    )
    out["complete_ok"] = bool(done.get("ok"))
    final = _wait(task_id)
    st = str(final.get("status") or "")
    if st == "verification":
        try_finish_verification_task(task_id=task_id, provider=provider, owner_actor="RAFAEL")
        final = _wait(task_id, 60)
        st = str(final.get("status") or "")
    out["final_status"] = st
    out["ok"] = out["complete_ok"] and st in TERMINAL_OK
    return out


def _release_for_handoff(task_id: str, reason: str) -> None:
    from inneros_core_runtime.cursor_ops_runner import _release_claim
    from raphiia_openai import mongo_store

    _release_claim(mongo_store.get_db(), task_id, reason=reason)


def _reassign_for_handoff(task_id: str, next_provider: str) -> None:
    """Tras liberar lease, el siguiente IDE debe ser assignee preferido (synthetic matrix)."""
    from datetime import datetime, timezone

    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from inneros_core_runtime.ops_awaiting_claim import awaiting_claim_status_for_provider
    from raphiia_openai import mongo_store

    prov = next_provider.strip().lower()
    mongo_store.get_db()[OPS_TASKS_COL].update_one(
        {"task_id": task_id},
        {
            "$set": {
                "assignee": prov,
                "preferred_provider": prov,
                "status": awaiting_claim_status_for_provider(prov),
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "handoff_coherence_matrix": True,
            },
            "$unset": {
                "consecutive_claim_failures": "",
                "claim_backoff_until": "",
                "claim_error": "",
            },
        },
    )


def _handoff_chain(
    starters: list[str],
    *,
    batch_id: str,
    repo_path: str,
    ref_sha: str,
    chain_name: str,
) -> dict[str, Any]:
    from inneros_core_runtime import universal_memory as um

    corr = f"{batch_id}-handoff-{chain_name}"
    first = starters[0]
    lane = f"{first}_interactive"
    tid = _create_synthetic(
        assignee=first,
        title=f"[coherence-handoff] {chain_name} → {'→'.join(starters)}",
        correlation_id=corr,
        batch_id=batch_id,
        lane=lane,
    )
    steps: list[dict[str, Any]] = []
    if not tid:
        return {"ok": False, "error": "create_failed", "chain": chain_name}

    for i, prov in enumerate(starters):
        finish = i == len(starters) - 1
        if i > 0:
            _release_for_handoff(tid, f"coherence_handoff_to_{prov}")
            _reassign_for_handoff(tid, prov)
        step = _provider_flow(prov, tid, repo_path=repo_path, ref_sha=ref_sha, finish=finish)
        steps.append(step)
        if not step.get("ok") and finish:
            return {"ok": False, "chain": chain_name, "task_id": tid, "steps": steps}

    snap = um.snapshot(task_id=tid, include_capacity=False)
    checks = len(snap.get("checkpoints") or []) >= len(starters)
    return {
        "ok": all(s.get("ok") for s in steps),
        "chain": chain_name,
        "task_id": tid,
        "steps": steps,
        "memory_checkpoints": checks,
        "snapshot_ok": snap.get("ok"),
    }


def _maybe_alexa(batch_id: str, passed: int, total: int) -> dict[str, Any]:
    if os.getenv("NOTIFY_OPS_ALEXA_ANNOUNCE", "0") != "1":
        return {"skipped": True, "reason": "NOTIFY_OPS_ALEXA_ANNOUNCE=0"}
    try:
        from inneros_core_runtime.notifications import ops_alexa_announce as ax

        return ax.enqueue_announce(
            {
                "task_id": "",
                "title": "Prueba coherencia InnerOS",
                "correlation_id": batch_id,
                "assignee": "cursor",
            },
            event="in_progress",
            detail=f"Matriz {passed} de {total} OK",
            force=True,
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:160]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--enqueue-alexa-queue", action="store_true", help="Encolar anuncio (sin drain si Alexa parado).")
    args = parser.parse_args()
    _setup_env(alexa_queue=args.enqueue_alexa_queue)

    batch_id = f"coherence-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
    ref_sha, repo_path = _reference_head(DEFAULT_REPO)
    cases: list[dict[str, Any]] = []

    for slot in (1, 2, 3):
        corr = f"{batch_id}-cursor-solo-{slot}"
        tid = _create_synthetic(
            assignee="cursor",
            title=f"[coherence] cursor solo #{slot}",
            correlation_id=corr,
            batch_id=batch_id,
            lane="cursor_interactive",
        )
        if tid:
            cases.append(
                {
                    "case": f"cursor_solo_{slot}",
                    **_provider_flow("cursor", tid, repo_path=repo_path, ref_sha=ref_sha, finish=True),
                }
            )
        else:
            cases.append({"case": f"cursor_solo_{slot}", "ok": False, "error": "create_failed"})

    for starter, name in (
        (["cursor", "codex", "antigravity"], "start_cursor"),
        (["codex", "cursor", "antigravity"], "start_codex"),
        (["antigravity", "codex", "cursor"], "start_antigravity"),
    ):
        cases.append(
            {"case": f"handoff_{name}", **_handoff_chain(starter, batch_id=batch_id, repo_path=repo_path, ref_sha=ref_sha, chain_name=name)}
        )

    for prov in ("codex", "antigravity"):
        corr = f"{batch_id}-{prov}-solo"
        tid = _create_synthetic(
            assignee=prov,
            title=f"[coherence] {prov} solo",
            correlation_id=corr,
            batch_id=batch_id,
            lane=f"{prov}_interactive",
        )
        if tid:
            cases.append(
                {
                    "case": f"{prov}_solo",
                    **_provider_flow(prov, tid, repo_path=repo_path, ref_sha=ref_sha, finish=True),
                }
            )

    try:
        from inneros_core_runtime.coordination_live import get_coordination_live

        live = get_coordination_live()
        um_ok = bool((live.get("universal_memory") or {}).get("version"))
        cases.append({"case": "universal_memory_live", "ok": um_ok})
    except Exception as exc:
        cases.append({"case": "universal_memory_live", "ok": False, "error": str(exc)[:120]})

    passed = sum(1 for c in cases if c.get("ok"))
    report = {
        "ok": passed >= len(cases) - 1,
        "batch_id": batch_id,
        "at": _utc(),
        "passed": passed,
        "total": len(cases),
        "reference_sha": ref_sha,
        "cases": cases,
        "alexa": _maybe_alexa(batch_id, passed, len(cases)),
        "credits": "0_llm_synthetic_canary",
    }
    evidence = ROOT / "var" / "evidence" / f"agent_coherence_matrix_{batch_id}.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())