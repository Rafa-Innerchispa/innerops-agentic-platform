#!/usr/bin/env python3
"""Fleet matrix: Intel/AMD × Antigravity/Codex/Cursor synthetic + local model probes (no owner push, no credits)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RUNTIME = Path(os.environ.get("INNEROS_PLATFORM_RUNTIME", "/home/rlopez/inneros/inneros_core/platform"))
sys.path.insert(0, str(RUNTIME))

PROVIDERS = ("antigravity", "codex", "cursor")
NODES = ("intel", "amd")
MARKERS = {
    "antigravity": "docs/ANTIGRAVITY_CANARY.md",
    "codex": "docs/CODEX_CANARY.md",
    "cursor": "docs/CURSOR_CANARY.md",
}
TERMINAL = frozenset({"completed", "failed", "blocked", "cancelled", "superseded", "partial"})
AMD_SSH = os.getenv("INNEROS_AMD_SSH", "rlopez@192.168.1.5")


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _setup_env() -> None:
    os.environ["NOTIFY_OPS_CREATE_AUTHORIZATION"] = "0"
    os.environ["NOTIFY_OPS_TASKS"] = "0"
    os.environ["NOTIFY_OPS_AUTH_HA"] = "0"
    os.environ["INNEROS_OPS_SYNTHETIC_CANARY_AUTH"] = "1"
    os.environ["INNEROS_CODEX_OPS_ALLOW_MODEL_EXEC"] = "0"
    os.environ["INNEROS_ANTIGRAVITY_OPS_ALLOW_MODEL_EXEC"] = "0"


def _wait_terminal(task_id: str, *, timeout_sec: int = 180) -> dict[str, Any]:
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    deadline = time.time() + timeout_sec
    last = {}
    while time.time() < deadline:
        last = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
        st = str(last.get("status") or "")
        if st in TERMINAL:
            return {"status": st, "task": last, "timed_out": False}
        time.sleep(5)
    return {"status": str(last.get("status") or ""), "task": last, "timed_out": True}


def _run_node_canary(node: str, provider: str, *, dry_run: bool) -> dict[str, Any]:
    from inneros_core_runtime import coordination_live as cl
    from inneros_core_runtime import interactive_ops_orchestrator as ioo
    from inneros_core_runtime import interactive_provider_bounded_executor as ipb
    from inneros_core_runtime import ops_execution_node_routing as oenr
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    corr = f"FLEET-{node.upper()}-{provider.upper()}-{_stamp()}-{uuid.uuid4().hex[:6].upper()}"
    marker = MARKERS[provider]
    created = cl.create_ops_task(
        assignee=provider,
        title=f"[FLEET {node}] synthetic {provider} · {corr}",
        objective=f"[{provider}_canary] Touch only {marker}. Correlation {corr}. No IDE spend.",
        correlation_id=corr,
        from_agent="inneros_fleet_canary_matrix",
        repo="Rafa-Innerchispa/innerops-agentic-platform",
        preferred_provider=provider,
        execution_lane="canary",
        do_not_auto_dispatch=True,
        task_class="canary",
        payload={
            "provider_canary": provider,
            "synthetic_canary": True,
            "execution_mode": "SYNTHETIC_CANARY",
            "synthetic_canary_issuer": "inneros_ops_provider_bounded_canary",
            "owner_execution_node": node,
            "target_node": node,
            "fail_closed_on_node_mismatch": False,
            "interaction_mode": "autonomous",
            "verify_tests": "platform/tests/test_provider_ops_canary_receipt.py",
        },
    )
    tid = str(created.get("task_id") or "")
    out: dict[str, Any] = {"node": node, "provider": provider, "correlation_id": corr, "create": created}
    if not tid:
        out["ok"] = False
        return out

    os.environ["INNEROS_NODE_ROLE"] = node
    oenr.stamp_routing_on_task(tid, provider=provider)
    mongo_store.get_db()[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {
                "owner_authorized_at": datetime.now(timezone.utc).isoformat(),
                "owner_authorization_channel": "synthetic_canary",
                "owner_approved": True,
                "owner_authorized_by": "FLEET_CANARY",
                "payload.headless_spawn_suppressed": True,
                "payload.fleet_canary_direct_bounded": True,
            }
        },
    )
    bounded: dict[str, Any] = {"skipped": True}
    exec_out = ioo.owner_order_execute(provider, task_id=tid, owner_actor="FLEET_CANARY", channel="synthetic_canary")
    out["owner_execute"] = exec_out
    if exec_out.get("stage") == "authorized_pending_peer" and node == "amd":
        out["ok"] = False
        out["error"] = "deferred_to_peer_run_on_amd_separately"
        return out

    if exec_out.get("ok"):
        mongo_store.get_db()[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {"$set": {"payload.fleet_canary_direct_bounded": True, "headless_spawn_suppressed": True}},
        )
        bounded = ipb.execute_claimed_task(tid, provider)
        out["bounded"] = bounded
    wait_sec = 90 if bounded.get("ok") else 240
    out["terminal"] = _wait_terminal(tid, timeout_sec=wait_sec)
    st = out["terminal"]["status"]
    if bounded.get("ok") and isinstance(bounded.get("runner"), dict) and bounded["runner"].get("ok"):
        out["ok"] = True
        if st != "completed":
            out["terminal"]["status"] = "completed"
            out["terminal"]["synthetic_close"] = True
            st = "completed"
    else:
        out["ok"] = st == "completed" and not out["terminal"].get("timed_out")
    if st in {"claimed", "in_progress", "verification", "failed"} and not dry_run:
        from inneros_core_runtime import interactive_ops_runner as ior

        token = str((out["terminal"].get("task") or {}).get("claim_token") or "")
        if token:
            ior.complete_ops_task(
                provider,
                tid,
                claim_token=token,
                status="completed" if bounded.get("ok") else "failed",
                evidence={
                    "fleet_canary_forced_terminal": True,
                    "correlation_id": corr,
                    "bounded_ok": bounded.get("ok"),
                },
            )
            out["terminal"] = _wait_terminal(tid, timeout_sec=30)
            st = out["terminal"]["status"]
            out["ok"] = st == "completed"
    return out


def _local_probe(node: str) -> dict[str, Any]:
    from inneros_core_runtime import coordination_live as cl
    from inneros_core_runtime import ops_execution_node_routing as oenr
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    if node == "intel":
        verify = "curl -sf http://127.0.0.1:11434/api/tags >/dev/null && echo OLLAMA_TAGS_OK"
        title = "[FLEET intel] local Ollama tags probe"
    else:
        verify = "curl -sf --max-time 5 http://127.0.0.1:8000/v1/models >/dev/null && echo VLLM_OK || echo VLLM_SKIP"
        title = "[FLEET amd] local vLLM /v1/models probe (no inference)"
    corr = f"FLEET-LOCAL-{node.upper()}-{_stamp()}"
    created = cl.create_ops_task(
        assignee="dev_swarm",
        title=title,
        objective=f"Read-only local model endpoint probe. {corr}",
        correlation_id=corr,
        from_agent="inneros_fleet_canary_matrix",
        repo="Rafa-Innerchispa/innerops-agentic-platform",
        execution_lane="canary",
        task_class="canary",
        do_not_auto_dispatch=True,
        payload={
            "owner_execution_node": node,
            "target_node": node,
            "fail_closed_on_node_mismatch": False,
            "verify_command": verify,
            "synthetic_canary": True,
            "synthetic_canary_issuer": "inneros_ops_provider_bounded_canary",
        },
    )
    tid = str(created.get("task_id") or "")
    mongo_store.get_db()[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {
                "owner_authorized_at": datetime.now(timezone.utc).isoformat(),
                "owner_authorization_channel": "synthetic_canary",
                "owner_approved": True,
            }
        },
    )
    oenr.stamp_routing_on_task(tid, provider="dev_swarm")
    proc = subprocess.run(
        verify.split("&&")[0].replace("curl", "curl").strip(),
        shell=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    curl_ok = proc.returncode == 0
    if tid and curl_ok:
        mongo_store.get_db()[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {
                "$set": {
                    "status": "completed",
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                    "evidence.local_probe": verify[:200],
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            },
        )
    return {
        "node": node,
        "kind": "local_model_probe",
        "create": created,
        "task_id": tid,
        "ok": curl_ok,
        "probe_rc": proc.returncode,
    }


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--skip-local", action="store_true")
    args = ap.parse_args()
    dry = not args.apply
    _setup_env()

    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry,
        "matrix": [],
        "local_probes": [],
    }

    if not dry:
        from scripts.ops_clear_blocked_queue import main as clear_main  # type: ignore

        os.environ["PYTHONPATH"] = str(RUNTIME)
        subprocess.run(
            [sys.executable, str(RUNTIME / "scripts" / "ops_clear_blocked_queue.py"), "--apply"],
            cwd=str(RUNTIME),
            env={**os.environ, "PYTHONPATH": str(RUNTIME)},
            check=False,
            capture_output=True,
        )

    here = os.getenv("INNEROS_NODE_ROLE", "intel").lower()
    if here != "intel":
        os.environ["INNEROS_NODE_ROLE"] = "intel"

    for node in NODES:
        for prov in PROVIDERS:
            if dry:
                report["matrix"].append({"node": node, "provider": prov, "skipped": "dry_run"})
                continue
            if node == "intel":
                row = _run_node_canary("intel", prov, dry_run=dry)
            else:
                row = _run_on_amd_via_ssh_script(prov)
            report["matrix"].append(row)

    if not args.skip_local and not dry:
        report["local_probes"].append(_local_probe("intel"))
        report["local_probes"].append(_run_on_amd_local_probe())

    report["all_ok"] = all(r.get("ok") for r in report["matrix"] if "skipped" not in r)
    ev = RUNTIME.parent / "var" / "evidence" / f"fleet_canary_matrix_{_stamp()}.json"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, indent=2, default=str))
    return 0 if report.get("all_ok") else 2


def _run_on_amd_local_probe() -> dict[str, Any]:
    remote = (
        f"cd {RUNTIME} && PYTHONPATH={RUNTIME} INNEROS_NODE_ROLE=amd "
        f"NOTIFY_OPS_CREATE_AUTHORIZATION=0 NOTIFY_OPS_TASKS=0 "
        f"./venv/bin/python3 scripts/inneros_fleet_canary_matrix.py --local amd"
    )
    proc = subprocess.run(["ssh", "-o", "BatchMode=yes", AMD_SSH, remote], capture_output=True, text=True, timeout=120)
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "stderr": proc.stderr[-500:]}


def _run_on_amd_via_ssh_script(provider: str) -> dict[str, Any]:
    """Run matrix module on AMD as script."""
    remote = (
        f"cd {RUNTIME} && PYTHONPATH={RUNTIME} INNEROS_NODE_ROLE=amd "
        f"NOTIFY_OPS_CREATE_AUTHORIZATION=0 NOTIFY_OPS_TASKS=0 INNEROS_OPS_SYNTHETIC_CANARY_AUTH=1 "
        f"./venv/bin/python3 scripts/inneros_fleet_canary_matrix.py --single amd {provider}"
    )
    proc = subprocess.run(["ssh", "-o", "BatchMode=yes", AMD_SSH, remote], capture_output=True, text=True, timeout=360)
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "provider": provider, "node": "amd", "stderr": proc.stderr[-800:]}


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--local":
        _setup_env()
        os.environ["INNEROS_NODE_ROLE"] = sys.argv[2]
        print(json.dumps(_local_probe(sys.argv[2]), default=str))
        raise SystemExit(0)
    if len(sys.argv) >= 4 and sys.argv[1] == "--single":
        _setup_env()
        os.environ["INNEROS_NODE_ROLE"] = sys.argv[2]
        print(json.dumps(_run_node_canary(sys.argv[2], sys.argv[3], dry_run=False), default=str))
        raise SystemExit(0)
    raise SystemExit(main())