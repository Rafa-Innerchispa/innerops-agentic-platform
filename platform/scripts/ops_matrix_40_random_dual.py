#!/usr/bin/env python3
"""Matrix 40 random: 20 internal (local) + 20 external (IDE/process) per node run.

IDE = SYNTHETIC_CANARY (zero credit). Owner ntfy auth suppressed for matrix window.
Run on target host: INNEROS_MATRIX_NODE=intel|amd PYTHONPATH=. ./venv/bin/python3 scripts/ops_matrix_40_random_dual.py
"""
from __future__ import annotations

import json
import os
import random
import socket
import sys
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["NOTIFY_OPS_CREATE_AUTHORIZATION"] = "0"
os.environ["NOTIFY_OPS_TASKS"] = "0"
os.environ["NOTIFY_OPS_AUTH_HA"] = "0"
os.environ["INNEROS_OPS_SYNTHETIC_CANARY_AUTH"] = "1"
os.environ.setdefault("INNEROS_CODEX_OPS_ALLOW_MODEL_EXEC", "0")
os.environ.setdefault("INNEROS_ANTIGRAVITY_OPS_ALLOW_MODEL_EXEC", "0")

NODE = (os.getenv("INNEROS_MATRIX_NODE") or "").strip().lower()
if NODE not in {"intel", "amd"}:
    host = socket.gethostname().lower()
    NODE = "amd" if "amd" in host or host.endswith("-5") else "intel"

CORR = f"matrix40r-{NODE}-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:8]}"
REPO = "Rafa-Innerchispa/innerops-agentic-platform"


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _base_payload(**extra: Any) -> dict[str, Any]:
    p = {
        "suppress_owner_whatsapp_auth": True,
        "owner_authorization_channel": "synthetic_canary",
        "matrix_probe": True,
        "matrix_batch": "40random",
        "matrix_correlation": CORR,
        "authorized_by": "RAFAEL_TEMP_WAIVE_WHATSAPP",
        "execution_node": NODE,
    }
    p.update(extra)
    return p


def _create(**kwargs: Any) -> dict[str, Any]:
    from inneros_core_runtime import coordination_live as cl

    kwargs.setdefault("from_agent", "RAFAEL")
    kwargs.setdefault("correlation_id", CORR)
    kwargs.setdefault("priority", "normal")
    kwargs.setdefault("execution_node", NODE)
    return cl.create_ops_task(**kwargs)


def _status(task_id: str) -> dict[str, Any]:
    from raphiia_openai import mongo_store
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL

    doc = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    return {
        "task_id": task_id,
        "status": doc.get("status"),
        "assignee": doc.get("assignee"),
        "execution_node": doc.get("execution_node")
        or (doc.get("payload") or {}).get("execution_node_resolved")
        or (doc.get("payload") or {}).get("execution_node"),
        "preferred_provider": doc.get("preferred_provider"),
        "host_ran": socket.gethostname(),
    }


def _ide_canary(provider: str, *, slot: int = 0) -> dict[str, Any]:
    markers = {
        "codex": "docs/CODEX_CANARY.md",
        "antigravity": "docs/ANTIGRAVITY_CANARY.md",
        "cursor": "docs/CURSOR_CANARY.md",
    }
    marker = markers[provider]
    created = _create(
        assignee=provider,
        title=f"[matrix40r/{NODE}/ext] {provider} synthetic canary slot={slot}",
        objective=(
            f"[{provider}_canary] Editar solo {marker}. Integrity dual-node host={NODE}. "
            "Sin producción ni secretos. Receipt=commit+unittest."
        ),
        repo=REPO,
        task_class="canary",
        execution_lane="canary",
        preferred_provider=provider,
        do_not_auto_dispatch=True,
        idempotency_key=f"{CORR}|ext|{provider}|{slot}",
        payload=_base_payload(
            provider_canary=provider,
            canary_slot=slot,
            execution_mode="SYNTHETIC_CANARY",
            synthetic_canary=True,
            synthetic_canary_issuer="ops_matrix_40_random_dual",
            owner_execution_node=NODE,
            target_node=NODE,
            fail_closed_on_node_mismatch=False,
            verify_tests="platform/tests/test_provider_ops_canary_receipt.py",
            fleet_canary_direct_bounded=True,
        ),
    )
    row: dict[str, Any] = {
        "lane": "external",
        "kind": "ide_canary",
        "provider": provider,
        "node": NODE,
        "create": {"ok": created.get("ok"), "task_id": created.get("task_id"), "error": created.get("error")},
    }
    if not created.get("ok"):
        row["ok"] = False
        return row
    tid = str(created.get("task_id") or "")
    from inneros_core_runtime import interactive_ops_orchestrator as ioo
    from inneros_core_runtime import interactive_provider_bounded_executor as ipbe
    from inneros_core_runtime import ops_execution_node_routing as oenr
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    os.environ["INNEROS_NODE_ROLE"] = NODE
    oenr.stamp_routing_on_task(tid, provider=provider)
    mongo_store.get_db()[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {
                "owner_authorized_at": _utc(),
                "owner_authorization_channel": "synthetic_canary",
                "owner_approved": True,
                "owner_authorized_by": "MATRIX40R",
                "payload.fleet_canary_direct_bounded": True,
                "headless_spawn_suppressed": True,
            }
        },
    )
    exec_lane = ioo.owner_order_execute(
        provider, task_id=tid, owner_actor="MATRIX40R", channel="synthetic_canary"
    )
    bounded: dict[str, Any] = {"skipped": True}
    if exec_lane.get("ok") and exec_lane.get("stage") != "authorized_pending_peer":
        bounded = ipbe.execute_claimed_task(tid, provider)
    elif exec_lane.get("stage") == "authorized_pending_peer":
        row["ok"] = False
        row["error"] = "deferred_to_peer"
        row["owner_execute"] = exec_lane
        row["final"] = _status(tid)
        return row
    row.update(
        {
            "ok": bool(bounded.get("ok")),
            "task_id": tid,
            "owner_execute_ok": bool(exec_lane.get("ok")),
            "exec_error": bounded.get("error"),
            "final": _status(tid),
        }
    )
    return row


def _internal(
    name: str,
    *,
    title: str,
    objective: str,
    assignee: str,
    preferred_provider: str,
    execution_lane: str,
    task_class: str,
    probe: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    created = _create(
        assignee=assignee,
        title=f"[matrix40r/{NODE}/int] {title}",
        objective=objective,
        task_class=task_class,
        execution_lane=execution_lane,
        preferred_provider=preferred_provider,
        repo=None,
        idempotency_key=f"{CORR}|int|{name}",
        payload=_base_payload(
            process_probe=name,
            repo_optional=True,
            worktree_required=False,
        ),
    )
    row: dict[str, Any] = {
        "lane": "internal",
        "kind": "local_process",
        "name": name,
        "node": NODE,
        "create": {"ok": created.get("ok"), "task_id": created.get("task_id"), "error": created.get("error")},
    }
    if not created.get("ok"):
        row["ok"] = False
        return row
    tid = str(created.get("task_id") or "")
    try:
        probe_out = probe()
        row["probe"] = probe_out
        row["ok"] = bool(probe_out.get("ok", True))
    except Exception as e:
        row["ok"] = False
        row["probe_error"] = f"{type(e).__name__}: {e}"
        row["trace"] = traceback.format_exc()[-400:]
    row["task_id"] = tid
    row["final"] = _status(tid)
    try:
        if row.get("ok"):
            from inneros_core_runtime import ops_lifecycle as ol

            ol.submit_matrix_probe_completion(
                tid,
                evidence={
                    "summary": f"matrix40r {name} on {NODE}",
                    "notes": json.dumps(row.get("probe") or {}, default=str)[:1800],
                    "evidence_source": "matrix40_internal_probe",
                },
                actor="INNEROS_MATRIX40R",
            )
            row["final"] = _status(tid)
    except Exception as e:
        row["completion_note"] = f"{type(e).__name__}: {e}"
    return row


# --- fixed probes ---


def probe_email() -> dict[str, Any]:
    from inneros_core_runtime.notifications.email_archive import get_email_archive_status

    return get_email_archive_status()


def probe_peer() -> dict[str, Any]:
    from inneros_core_runtime.agents import ag41_peer_ops_executor as peer

    snap = peer.peer_ops_snapshot()
    matrix = peer.peer_node_capability_matrix()
    return {
        "ok": True,
        "snapshot_ok": bool((snap or {}).get("ok", True)),
        "matrix_ok": bool((matrix or {}).get("ok", True)),
        "services": (peer.list_peer_ops_services() or {}).get("count"),
    }


def probe_commerce() -> dict[str, Any]:
    # Package __init__ pulls FastAPI via CommerceService — probe JSON catalog only.
    try:
        data_path = ROOT / "inneros_commerce" / "data" / "catalog_approved.json"
        seed = ROOT / "inneros_commerce" / "data" / "catalog_approved_seed.json"
        for candidate in (data_path, seed):
            if not candidate.is_file():
                continue
            data = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                items = data.get("items") or data.get("skus") or data
                n = len(items) if hasattr(items, "__len__") else 1
            elif isinstance(data, list):
                n = len(data)
            else:
                n = 1
            return {
                "ok": True,
                "module": "catalog_json_file",
                "path": candidate.name,
                "sample_count": n,
                "host": socket.gethostname(),
                "pkg_present": (ROOT / "inneros_commerce").is_dir(),
            }
        return {"ok": False, "error": "catalog_json_missing"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def probe_guardian() -> dict[str, Any]:
    from inneros_core_runtime.agents import ag42_service_guardian as g

    fn = getattr(g, "run_service_guardian", None)
    if not fn:
        return {"ok": True, "note": "module_present"}
    try:
        return fn(dry_run=True)
    except TypeError:
        out = fn()
        return out if isinstance(out, dict) else {"ok": True, "result": out}


def probe_video() -> dict[str, Any]:
    try:
        from raphiia_openai.video_pipeline import pipeline as vp

        if hasattr(vp, "health"):
            return vp.health()
        return {"ok": True, "note": "pipeline_import_ok", "host": socket.gethostname()}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def probe_local_model() -> dict[str, Any]:
    try:
        from raphiia_openai import local_model_router as lmr

        for name in ("health", "router_status", "status"):
            fn = getattr(lmr, name, None)
            if callable(fn):
                out = fn()
                if isinstance(out, dict):
                    out.setdefault("ok", True)
                    out["probe_fn"] = name
                    out["node"] = NODE
                    return out
        return {"ok": True, "note": "router_present", "node": NODE}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def probe_quote_invoice() -> dict[str, Any]:
    from inneros_core_runtime.agents.ag49_local_dispatcher import TASK_ROUTES

    return {
        "ok": True,
        "quote": "quote" in TASK_ROUTES,
        "invoice": "invoice" in TASK_ROUTES or "factura" in TASK_ROUTES,
        "routes": len(TASK_ROUTES),
    }


def probe_device_fabric() -> dict[str, Any]:
    try:
        from inneros_core_runtime import device_fabric as df

        if hasattr(df, "health"):
            return df.health()
        return {"ok": True, "note": "device_fabric_present"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def probe_coord_plane() -> dict[str, Any]:
    from raphiia_openai import mongo_store

    db = mongo_store.get_db()
    return {
        "ok": True,
        "ops_est": db["ralfia_ops_tasks"].estimated_document_count(),
        "host": socket.gethostname(),
        "node": NODE,
    }


def probe_linkedin() -> dict[str, Any]:
    from raphiia_openai import linkedin_client as lc

    st = lc.config_status()
    return {"ok": True, "ready": st.get("ready"), "status": st}


def _ext_process(
    name: str,
    *,
    title: str,
    objective: str,
    assignee: str,
    preferred_provider: str,
    execution_lane: str,
    task_class: str,
    probe: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """External-facing process probe (not IDE credit lane)."""
    created = _create(
        assignee=assignee,
        title=f"[matrix40r/{NODE}/ext] {title}",
        objective=objective,
        task_class=task_class,
        execution_lane=execution_lane,
        preferred_provider=preferred_provider,
        repo=None,
        idempotency_key=f"{CORR}|extproc|{name}",
        payload=_base_payload(process_probe=name, external_process=True, repo_optional=True),
    )
    row: dict[str, Any] = {
        "lane": "external",
        "kind": "ext_process",
        "name": name,
        "node": NODE,
        "create": {"ok": created.get("ok"), "task_id": created.get("task_id"), "error": created.get("error")},
    }
    if not created.get("ok"):
        row["ok"] = False
        return row
    tid = str(created.get("task_id") or "")
    try:
        probe_out = probe()
        row["probe"] = probe_out
        row["ok"] = bool(probe_out.get("ok", True))
    except Exception as e:
        row["ok"] = False
        row["probe_error"] = f"{type(e).__name__}: {e}"
        row["trace"] = traceback.format_exc()[-400:]
    row["task_id"] = tid
    row["final"] = _status(tid)
    return row


def main() -> int:
    external_providers = ["codex", "antigravity", "cursor"]
    seed_raw = os.getenv("MATRIX_RANDOM_SEED", "").strip()
    rng = random.Random(int(seed_raw) if seed_raw.isdigit() else None)

    local_pref = "local-amd-5" if NODE == "amd" else "local-intel-4"
    internal_pool = [
        ("email_archive", "Email archive status", "get_email_archive_status read-only", "ralfia", "ralfia", "email_intelligence", "business_ops", probe_email),
        ("peer_ops", "Peer ops snapshot+matrix", "AG-41 peer_ops_snapshot + capability matrix", "ralfia", "ralfia", "capability_runtime", "operational", probe_peer),
        ("commerce_catalog", "Commerce catalog JSON", "inneros_commerce catalog read-only", "ralfia", "ralfia", "capability_runtime", "business_ops", probe_commerce),
        ("service_guardian", "Service guardian dry-run", "AG-42 guardian local", "ralfia", "ralfia", "capability_runtime", "operational", probe_guardian),
        ("local_model", f"Local model router {NODE}", f"Health modelos locales nodo {NODE}", "qwen-coding", local_pref, "internal", "read_only", probe_local_model),
        ("coord_plane", "Coordination plane Mongo", "Ops task collection liveness", "dev_swarm", "dev_swarm", "local_dev_swarm", "read_only", probe_coord_plane),
        ("quote_invoice_routes", "AG-49 routes", "Quote/invoice dispatcher routes", "ralfia", "ralfia", "capability_runtime", "business_ops", probe_quote_invoice),
        ("device_fabric", "Device fabric", "Device fabric health read-only", "ralfia", "ralfia", "capability_runtime", "operational", probe_device_fabric),
        ("linkedin_ready", "LinkedIn config", "LinkedIn config_status", "ralfia", "ralfia", "capability_runtime", "operational", probe_linkedin),
        ("video_pipeline", "Video pipeline", "Video pipeline health local", "ralfia", "ralfia", "capability_runtime", "media", probe_video),
    ]

    ext_process_pool = [
        ("linkedin_ext", "LinkedIn readiness ext", "LinkedIn config_status process lane", "ralfia", "ralfia", "capability_runtime", "operational", probe_linkedin),
        ("device_ext", "Device fabric ext", "Device fabric external process lane", "ralfia", "ralfia", "capability_runtime", "operational", probe_device_fabric),
        ("local_model_ext", "Local model ext tag", f"Model router external-lane tag on {NODE}", "qwen-coding", local_pref, "internal", "read_only", probe_local_model),
        ("coord_ext", "Coord plane ext", "Mongo ops estimate external lane", "dev_swarm", "dev_swarm", "local_dev_swarm", "read_only", probe_coord_plane),
        ("guardian_ext", "Guardian ext", "AG-42 dry-run external lane", "ralfia", "ralfia", "capability_runtime", "operational", probe_guardian),
    ]

    internal_jobs: list[tuple] = []
    for i in range(20):
        name, title, objective, assignee, pref, elane, tclass, probe = rng.choice(internal_pool)
        internal_jobs.append((f"{name}_s{i}", title, objective, assignee, pref, elane, tclass, probe))

    external_jobs: list[dict[str, Any]] = []
    for i in range(20):
        if rng.random() < 0.65:
            external_jobs.append({"kind": "ide", "provider": rng.choice(external_providers), "slot": i})
        else:
            spec = rng.choice(ext_process_pool)
            external_jobs.append({"kind": "ext_process", "spec": spec})

    rng.shuffle(internal_jobs)
    rng.shuffle(external_jobs)
    run_plan: list[tuple[str, Any]] = [("internal", j) for j in internal_jobs] + [("external", j) for j in external_jobs]
    rng.shuffle(run_plan)

    report: dict[str, Any] = {
        "ok": True,
        "batch": "40random",
        "generated_at": _utc(),
        "correlation_id": CORR,
        "node": NODE,
        "hostname": socket.gethostname(),
        "whatsapp_auth": "suppressed",
        "ntfy_owner_auth": "suppressed",
        "credit_policy": "external=synthetic_canary; internal=local_probes",
        "internal_target": 20,
        "external_target": 20,
        "results": [],
    }

    def _run_one(lane: str, job: Any) -> dict[str, Any]:
        if lane == "internal":
            name, title, objective, assignee, pref, elane, tclass, probe = job
            return _internal(
                name,
                title=title,
                objective=objective,
                assignee=assignee,
                preferred_provider=pref,
                execution_lane=elane,
                task_class=tclass,
                probe=probe,
            )
        if job.get("kind") == "ide":
            return _ide_canary(str(job["provider"]), slot=int(job["slot"]))
        spec = job["spec"]
        return _ext_process(
            spec[0],
            title=spec[1],
            objective=spec[2],
            assignee=spec[3],
            preferred_provider=spec[4],
            execution_lane=spec[5],
            task_class=spec[6],
            probe=spec[7],
        )

    for lane, job in run_plan:
        try:
            report["results"].append(_run_one(lane, job))
        except Exception as e:
            report["results"].append(
                {
                    "ok": False,
                    "lane": lane,
                    "node": NODE,
                    "error": str(e),
                    "trace": traceback.format_exc()[-400:],
                }
            )
        time.sleep(0.12)

    report["count"] = len(report["results"])
    report["passed"] = sum(1 for r in report["results"] if r.get("ok"))
    report["failed"] = report["count"] - report["passed"]
    report["external_passed"] = sum(1 for r in report["results"] if r.get("lane") == "external" and r.get("ok"))
    report["internal_passed"] = sum(1 for r in report["results"] if r.get("lane") == "internal" and r.get("ok"))
    report["external_count"] = sum(1 for r in report["results"] if r.get("lane") == "external" or r.get("kind") in {"ide_canary", "ext_process"})
    report["internal_count"] = sum(1 for r in report["results"] if r.get("lane") == "internal" or r.get("kind") == "local_process")
    report["ok"] = report["failed"] == 0 and report["count"] == 40

    out_path = ROOT.parent / "var" / "evidence" / f"ops_matrix_40r_{CORR}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({**report, "path": str(out_path)}, indent=2, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
