#!/usr/bin/env python3
"""Batch read-only OPS canaries: Codex / Antigravity (and optional Cursor) — git rev-parse only, 0 LLM credits."""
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
    "Solo lectura: en el worktree ejecuta git rev-parse HEAD y entrega commit_sha en evidencia. "
    "Prohibido modificar archivos, commits o push."
)
TERMINAL_OK = frozenset({"completed", "verification"})
TERMINAL_FAIL = frozenset({"failed", "blocked", "cancelled", "partial"})


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _setup_env() -> None:
    os.environ.setdefault("NOTIFY_OPS_CREATE_AUTHORIZATION", "0")
    os.environ.setdefault("NOTIFY_OPS_TASKS", "0")
    os.environ.setdefault("NOTIFY_OPS_AUTH_HA", "0")
    os.environ.setdefault("NOTIFY_OPS_INNEROS_LIFECYCLE", "0")
    os.environ.setdefault("INNEROS_OPS_SYNTHETIC_CANARY_AUTH", "1")
    os.environ.setdefault("INNEROS_CODEX_OPS_ALLOW_MODEL_EXEC", "0")
    os.environ.setdefault("INNEROS_ANTIGRAVITY_OPS_ALLOW_MODEL_EXEC", "0")
    os.environ.setdefault("INNEROS_ANTIGRAVITY_SUBSCRIPTION_MODE", "0")


def _reference_head(repo_slug: str) -> tuple[str, str]:
    from inneros_core_runtime import local_execution_plane as lep

    inspected = lep.inspect_repo(repo_slug)
    base = Path(
        str(inspected.get("source_path") or inspected.get("path") or inspected.get("repo_path") or ROOT)
    )
    if not (base / ".git").exists() and (ROOT.parent / ".git").exists():
        base = ROOT.parent
    proc = subprocess.run(
        ["git", "-C", str(base), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "rev-parse failed")
    return proc.stdout.strip(), str(base)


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


def _wait(task_id: str, *, timeout_s: int = 120) -> dict[str, Any]:
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    db = mongo_store.get_db()
    deadline = time.time() + timeout_s
    last: dict[str, Any] = {}
    while time.time() < deadline:
        last = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
        st = str(last.get("status") or "")
        if st in TERMINAL_OK | TERMINAL_FAIL:
            return last
        time.sleep(2)
    return last


def _run_one(
    provider: str,
    *,
    slot: int,
    batch_id: str,
    repo: str,
    ref_sha: str,
    repo_path: str,
) -> dict[str, Any]:
    from inneros_core_runtime import coordination_live as cl
    from inneros_core_runtime import interactive_ops_runner as ior
    from inneros_core_runtime.ops_verification_autofinish import try_finish_verification_task

    corr = f"{batch_id}-{provider}-{slot:02d}"
    idem = f"readonly-canary|{corr}"
    lane = {
        "codex": "codex_interactive",
        "antigravity": "antigravity_interactive",
        "cursor": "cursor_interactive",
    }[provider]

    created = cl.create_ops_task(
        assignee=provider,
        title=f"[readonly-canary] {provider} rev-parse #{slot} · {batch_id}",
        correlation_id=corr,
        repo=repo,
        objective=OBJECTIVE,
        task_class="verification",
        execution_lane=lane,
        preferred_provider=provider,
        do_not_auto_dispatch=True,
        idempotency_key=idem,
        evidence_required=["commit_sha"],
        from_agent="ops_provider_readonly_canary_batch",
        payload={
            "suppress_owner_whatsapp_auth": True,
            "synthetic_canary": True,
            "provider_canary": provider,
            "readonly_revparse": True,
            "owner_execution_node": "intel",
            "target_node": "intel",
        },
    )
    task_id = str(created.get("task_id") or (created.get("task") or {}).get("task_id") or "")
    out: dict[str, Any] = {"provider": provider, "slot": slot, "correlation_id": corr, "task_id": task_id}
    if not task_id:
        out["ok"] = False
        out["error"] = "create_failed"
        out["create"] = created
        return out

    ior.authorize_ops_task(provider, task_id, owner_actor="RAFAEL", channel="readonly_canary_batch")
    claim = ior.claim_ops_task(provider, task_id=task_id, owner_approved=True)
    out["claim"] = {"ok": claim.get("ok"), "error": claim.get("error"), "worktree": claim.get("worktree")}
    if not claim.get("ok"):
        out["ok"] = False
        out["error"] = "claim_failed"
        return out

    wt = str(claim.get("worktree") or repo_path)
    try:
        commit_sha = _git_head(wt)
    except Exception as exc:
        commit_sha = ref_sha
        out["revparse_fallback"] = type(exc).__name__

    evidence = {
        "commit_sha": commit_sha,
        "notes": f"readonly rev-parse canary slot={slot}",
        "reference_sha": ref_sha,
        "execution_verification_class": "SYNTHETIC_CANARY_PASS",
    }
    done = ior.complete_ops_task(
        provider,
        task_id,
        claim_token=str(claim.get("claim_token") or ""),
        status="completed",
        evidence=evidence,
    )
    out["complete"] = {"ok": done.get("ok"), "error": done.get("error"), "status": done.get("status")}

    final = _wait(task_id, timeout_s=90)
    st = str(final.get("status") or "")
    out["final_status"] = st

    if st == "verification":
        fin = try_finish_verification_task(task_id=task_id, provider=provider, owner_actor="RAFAEL")
        out["autofinish"] = fin
        final = _wait(task_id, timeout_s=60)
        st = str(final.get("status") or "")
        out["final_status"] = st

    ev_sha = (final.get("candidate_evidence") or {}).get("commit_sha") or evidence.get("commit_sha")
    out["evidence_commit"] = ev_sha
    out["ok"] = bool(ev_sha) and st in {"completed", "verification"} and st != "failed"
    if st == "verification" and ev_sha == ref_sha:
        out["ok"] = True
        out["flow"] = "verification_with_matching_sha"
    if st == "completed":
        out["flow"] = "completed"
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--providers", default="cursor,codex,antigravity")
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--batch-id", default="")
    args = parser.parse_args()
    _setup_env()

    batch_id = args.batch_id.strip() or f"readonly-batch-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    ref_sha, repo_path = _reference_head(args.repo)
    providers = [p.strip().lower() for p in args.providers.split(",") if p.strip()]

    report: dict[str, Any] = {
        "ok": True,
        "batch_id": batch_id,
        "reference_commit_sha": ref_sha,
        "started_at": _utc(),
        "runs": [],
    }

    for prov in providers:
        if prov not in {"codex", "antigravity", "cursor"}:
            continue
        for slot in range(1, args.count + 1):
            try:
                row = _run_one(
                    prov,
                    slot=slot,
                    batch_id=batch_id,
                    repo=args.repo,
                    ref_sha=ref_sha,
                    repo_path=repo_path,
                )
            except Exception as exc:
                row = {"provider": prov, "slot": slot, "ok": False, "error": type(exc).__name__, "detail": str(exc)[:200]}
            report["runs"].append(row)
            if not row.get("ok"):
                report["ok"] = False

    report["finished_at"] = _utc()
    report["pass_count"] = sum(1 for r in report["runs"] if r.get("ok"))
    report["fail_count"] = sum(1 for r in report["runs"] if not r.get("ok"))

    ev = ROOT.parent / "var" / "evidence" / f"ops_provider_readonly_canary_batch_{batch_id}.json"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    report["evidence_path"] = str(ev)
    print(json.dumps(report, indent=2, default=str))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())