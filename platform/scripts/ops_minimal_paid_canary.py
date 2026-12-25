#!/usr/bin/env python3
"""One minimal LLM-touch canary per provider (Codex CLI / Antigravity bounded) using economy model pins."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MARKERS = {"codex": "docs/CODEX_CANARY.md", "antigravity": "docs/ANTIGRAVITY_CANARY.md"}
TERMINAL = frozenset({"completed", "failed", "blocked", "cancelled", "partial", "verification"})


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _setup_notify_off() -> None:
    os.environ.setdefault("NOTIFY_OPS_CREATE_AUTHORIZATION", "0")
    os.environ.setdefault("NOTIFY_OPS_TASKS", "0")
    os.environ.setdefault("NOTIFY_OPS_INNEROS_LIFECYCLE", "0")


def _wait(task_id: str, timeout: int = 300) -> dict[str, Any]:
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    db = mongo_store.get_db()
    end = time.time() + timeout
    last: dict[str, Any] = {}
    while time.time() < end:
        last = db[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
        if str(last.get("status") or "") in TERMINAL:
            return last
        time.sleep(3)
    return last


def _run(provider: str, *, model: str, dry_run: bool) -> dict[str, Any]:
    from inneros_core_runtime import coordination_live as cl
    from inneros_core_runtime import interactive_ops_runner as ior
    from inneros_core_runtime import interactive_provider_bounded_executor as ipbe
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    marker = MARKERS[provider]
    corr = f"minimal-paid-{provider}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
    objective = (
        f"Abre solo {marker}. Añade una línea al final: "
        f"`<!-- minimal-llm-canary {_utc()} -->`. No abras otros archivos."
    )
    if dry_run:
        return {"ok": True, "dry_run": True, "provider": provider, "model": model, "objective": objective}

    os.environ["INNEROS_CODEX_SPAWN_ON_CLAIM"] = "0"
    os.environ["INNEROS_ANTIGRAVITY_SPAWN_ON_CLAIM"] = "0"

    # Pin economy model for this OPS only.
    os.environ[f"{provider.upper()}_OPS_PINNED_MODEL"] = model

    created = cl.create_ops_task(
        assignee=provider,
        title=f"[minimal-paid] {provider} LLM ping · {corr}",
        correlation_id=corr,
        repo="Rafa-Innerchispa/innerops-agentic-platform",
        objective=objective,
        task_class="canary",
        execution_lane="canary",
        preferred_provider=provider,
        preferred_model=model,
        idempotency_key=corr,
        from_agent="ops_minimal_paid_canary",
        payload={
            "suppress_owner_whatsapp_auth": True,
            "minimal_paid_canary": True,
            "interaction_mode": "autonomous",
            "budget_estimate": {"usd_max": 0.15, "tokens_max": 8000},
            "owner_execution_node": "intel",
            "target_node": "intel",
        },
        do_not_auto_dispatch=False,
    )
    tid = str(created.get("task_id") or (created.get("task") or {}).get("task_id") or "")
    out: dict[str, Any] = {"provider": provider, "model": model, "task_id": tid, "correlation_id": corr}
    if not tid:
        out["ok"] = False
        out["create"] = created
        return out

    ior.authorize_ops_task(provider, tid, owner_actor="RAFAEL", channel="minimal_paid_canary")
    from inneros_core_runtime.execution_resource_guard import release_stale_active_reservation
    from inneros_core_runtime.ops_deploy_execution_pause import unlock_owner_autonomous_dispatch

    release_stale_active_reservation(tid)
    unlock_owner_autonomous_dispatch(tid)
    mongo_store.get_db()[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {
                "preferred_model": model,
                "effective_model": model,
                "do_not_auto_dispatch": False,
                "payload.interaction_mode": "autonomous",
                "payload.do_not_auto_dispatch": False,
                "do_not_auto_dispatch": False,
            }
        },
    )
    claim = ior.claim_ops_task(provider, task_id=tid, owner_approved=True)
    out["claim_ok"] = bool(claim.get("ok"))
    if not claim.get("ok"):
        out["ok"] = False
        out["claim"] = claim
        return out

    # Enable paid path for this run only (owner already authorized + grant auto from authorize).
    if provider == "codex":
        os.environ["INNEROS_CODEX_OPS_ALLOW_MODEL_EXEC"] = "1"
    else:
        os.environ["INNEROS_ANTIGRAVITY_OPS_ALLOW_MODEL_EXEC"] = "1"

    exec_out = ipbe.execute_claimed_task(tid, provider)
    out["execution"] = {
        "ok": exec_out.get("ok"),
        "error": exec_out.get("error"),
        "primary": (exec_out.get("runner") or {}).get("primary") if isinstance(exec_out.get("runner"), dict) else exec_out.get("primary"),
    }
    final = _wait(tid)
    out["final_status"] = final.get("status")
    out["model_journal"] = (final.get("model_execution_journal") or [])[-1:] if final else []
    out["usage"] = out["model_journal"][0].get("usage") if out.get("model_journal") else None
    st = str(final.get("status") or "")
    journal = out.get("model_journal") or []
    verified_llm = False
    if journal and isinstance(journal[0], dict):
        verified_llm = journal[0].get("execution_verification_class") == "PROVIDER_REAL_EXECUTION_VERIFIED"
    out["ok"] = (
        st == "completed"
        or (st in {"verification", "partial", "blocked"} and bool(out.get("usage")))
        or (
            verified_llm
            and (
                journal[0].get("codex_thread_id")
                or journal[0].get("usage")
                or journal[0].get("transport") in {"codex_cli_exec", "temporal_bounded_executor"}
            )
        )
    )
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--providers", default="codex")
    parser.add_argument("--codex-model", default="")
    parser.add_argument("--antigravity-model", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    _setup_notify_off()

    from inneros_core_runtime.ops_internal_model_policy import economy_model

    models = {
        "codex": args.codex_model.strip() or economy_model("codex"),
        "antigravity": args.antigravity_model.strip() or economy_model("antigravity"),
    }

    report: dict[str, Any] = {"started_at": _utc(), "runs": [], "ok": True}
    for prov in [p.strip() for p in args.providers.split(",") if p.strip()]:
        if prov not in models:
            continue
        row = _run(prov, model=models[prov], dry_run=args.dry_run)
        report["runs"].append(row)
        if not row.get("ok"):
            report["ok"] = False
    report["finished_at"] = _utc()
    ev = ROOT.parent / "var" / "evidence" / f"ops_minimal_paid_canary_{_utc().replace(':', '')}.json"
    if not args.dry_run:
        ev.parent.mkdir(parents=True, exist_ok=True)
        ev.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        report["evidence_path"] = str(ev)
    print(json.dumps(report, indent=2, default=str))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())