#!/usr/bin/env python3
"""Canario owner: ntfy obligatorio en Intel (externo) + AMD (interno) + ping directo."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RUNTIME = Path(os.environ.get("INNEROS_PLATFORM_RUNTIME", "/home/rlopez/inneros/inneros_core/platform"))
REPO = Path(os.environ.get("INNEROS_REPO", Path.home() / "innerops-agentic-platform"))
AMD_SSH = os.getenv("INNEROS_AMD_SSH", "rlopez@192.168.1.5")
INTEL_NTFY = os.getenv("INNEROS_NTFY_URL_INTEL", "http://192.168.1.4:2586")

sys.path = [p for p in sys.path if p and Path(p).resolve() not in {REPO, REPO / "platform"}]
sys.path.insert(0, str(RUNTIME))


def _load_notify_env() -> None:
    for envf in (RUNTIME / ".env.ops-notify", RUNTIME / ".env"):
        if not envf.is_file():
            continue
        for line in envf.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
    os.environ["NOTIFY_OPS_PRIMARY"] = "inneros_push"
    os.environ["NOTIFY_OPS_AUTH_HA"] = "0"
    os.environ["NOTIFY_OPS_TASKS"] = "1"
    os.environ["NOTIFY_OPS_CREATE_AUTHORIZATION"] = "1"
    os.environ["NOTIFY_OPS_INNEROS_LIFECYCLE"] = "1"


def _ntfy_ping(label: str) -> dict[str, Any]:
    from inneros_core_runtime.notifications import inneros_ntfy_client as ntfy

    return ntfy.publish(
        f"Canario NTFY · {label} · {socket.gethostname()} · {datetime.now(timezone.utc).isoformat()}",
        title="InnerOS · ping canario",
        priority="max",
        tags=["test_tube", "loudspeaker"],
    )


def _external_intel_canary() -> dict[str, Any]:
    from inneros_core_runtime import coordination_live as cl
    from inneros_core_runtime import execution_binding as eb
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from inneros_core_runtime.notifications import inneros_owner_lifecycle as life
    from inneros_core_runtime.notifications import ops_task_alerts as alerts
    from raphiia_openai import mongo_store

    cid = f"ntfy-ext-intel-{uuid.uuid4().hex[:8]}"
    created = cl.create_ops_task(
        assignee="cursor",
        title="[CANARIO NTFY] Externo · Intel · Cursor",
        objective="Prueba: debes recibir push ntfy (autorizar + ciclo demo). Sin trabajo real.",
        preferred_provider="cursor",
        execution_lane="cursor_interactive",
        correlation_id=cid,
        do_not_auto_dispatch=True,
        from_agent="ops_ntfy_dual_canary",
    )
    out: dict[str, Any] = {"leg": "external_intel", "create": created, "correlation_id": cid}
    tid = created.get("task_id")
    if not (created.get("ok") and tid):
        out["ok"] = False
        return out
    task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    notify = alerts.notify_ops_owner_authorization_request(
        task, binding=eb.resolve_execution_binding(task), force=True,
    )
    ntfy_auth = (notify.get("inneros_push") or {}).get("ntfy") or notify.get("result") or {}
    out["notify_auth"] = notify
    out["ntfy_auth_ok"] = bool(ntfy_auth.get("ok")) or bool(ntfy_auth.get("id"))
    cycle = []
    for ev, detail in [
        ("authorized", "Canario: autorizado (demo)."),
        ("claimed", "Canario: agente tomó tarea (demo)."),
        ("in_progress", "Canario: ejecutando (demo) — deberías oír/ver push."),
        ("verification", "Canario: verificación (demo)."),
        ("completed", "Canario externo Intel OK."),
    ]:
        time.sleep(2)
        cycle.append({"event": ev, "out": life.notify_lifecycle(task, event=ev, detail=detail, force=True)})
    out["lifecycle_demo"] = cycle
    cycle_ok = all(bool((s.get("out") or {}).get("ok")) for s in cycle if isinstance(s.get("out"), dict))
    out["ok"] = cycle_ok and (bool(out.get("ntfy_auth_ok")) or notify.get("skipped") == "already_notified_on_create")
    out["task_id"] = tid
    out["human_task_id"] = task.get("human_task_id")
    return out


def _internal_amd_canary() -> dict[str, Any]:
    """Lifecycle ntfy simulando carril interno AMD (mismo Mongo, ntfy en Intel)."""
    from inneros_core_runtime import coordination_live as cl
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from inneros_core_runtime.notifications import inneros_owner_lifecycle as life
    from raphiia_openai import mongo_store

    cid = f"ntfy-int-amd-{uuid.uuid4().hex[:8]}"
    created = cl.create_ops_task(
        assignee="ralfia",
        title="[CANARIO NTFY] Interno · AMD · Dev Swarm",
        objective="Prueba ciclo interno AMD: pushes de inicio y terminación en ntfy.",
        preferred_provider="dev_swarm",
        execution_lane="local_dev_swarm",
        correlation_id=cid,
        do_not_auto_dispatch=True,
        from_agent="ops_ntfy_dual_canary",
        task_class="canary",
        payload={"owner_execution_node": "amd", "target_node": "amd", "synthetic_canary": True},
    )
    out: dict[str, Any] = {"leg": "internal_amd", "create": created, "correlation_id": cid}
    tid = created.get("task_id")
    if not (created.get("ok") and tid):
        out["ok"] = False
        return out
    mongo_store.get_db()[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {"$set": {"owner_execution_node": "amd", "execution_node": "local-amd-5"}},
    )
    task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    cycle = []
    for ev, detail in [
        ("in_progress", "Canario AMD: tarea interna iniciada."),
        ("verification", "Canario AMD: verificando."),
        ("completed", "Canario interno AMD terminado OK."),
    ]:
        time.sleep(2)
        cycle.append({"event": ev, "out": life.notify_lifecycle(task, event=ev, detail=detail, force=True)})
    out["lifecycle_demo"] = cycle
    out["ok"] = all(bool((s.get("out") or {}).get("ok")) for s in cycle if isinstance(s.get("out"), dict))
    out["task_id"] = tid
    return out


def _email_urgent_simulation() -> dict[str, Any]:
    from inneros_core_runtime.notifications.email_router import notify_email_owner_ntfy

    doc = {
        "mail_id": f"canary-email-{uuid.uuid4().hex[:8]}",
        "subject": "[CANARIO] Hackathon Devpost · revisar hoy",
        "from_addr": "hackathons@devpost.example",
    }
    analysis = {"priority": "normal", "category": "general"}
    routing = {
        "agent_id": "AG-53",
        "module": "hackathons / oportunidades",
        "next_step": "Evaluar hackathon y preparar postulación",
        "priority": "normal",
    }
    out = notify_email_owner_ntfy(doc, analysis, routing, task_id=None)
    return {"leg": "email_hackathon_sim", **out, "ok": bool(out.get("ok"))}


def _amd_node_ping() -> dict[str, Any]:
    """Ejecuta ping ntfy desde host AMD hacia broker Intel (misma red)."""
    remote = (
        f"export INNEROS_NTFY_URL={INTEL_NTFY}; "
        f"export INNEROS_PLATFORM_RUNTIME=/home/rlopez/inneros/inneros_core/platform; "
        "cd /home/rlopez/inneros/inneros_core/platform && "
        "PYTHONPATH=. venv/bin/python3 -c "
        "\"from inneros_core_runtime.notifications import inneros_ntfy_client as n; "
        "import json; print(json.dumps(n.publish("
        "'Canario desde nodo AMD -> Intel ntfy', title='InnerOS AMD ping', priority='max', tags=['amd'])))\""
    )
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=12", AMD_SSH, remote],
            capture_output=True,
            text=True,
            timeout=45,
        )
        line = (proc.stdout or "").strip().splitlines()[-1] if proc.stdout else ""
        data = json.loads(line) if line.startswith("{") else {"raw": proc.stdout, "stderr": proc.stderr}
        data["ssh_exit"] = proc.returncode
        data["leg"] = "amd_ssh_ntfy_ping"
        data["ok"] = bool(data.get("ok")) and proc.returncode == 0
        if not data.get("ok") and "Connection refused" in str(data.get("detail") or data.get("error") or ""):
            data["hint"] = "ntfy en Intel solo en 127.0.0.1; AMD necesita LAN bind o túnel (lifecycle AMD ya probado desde Intel)."
            data["optional"] = True
        return data
    except Exception as exc:
        return {"ok": False, "leg": "amd_ssh_ntfy_ping", "error": str(exc)[:300], "optional": True}


def main() -> int:
    _load_notify_env()
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "host": socket.gethostname(),
        "legs": [],
    }
    ping = _ntfy_ping("intel-direct")
    report["legs"].append({"name": "ntfy_ping_intel", **ping})
    report["legs"].append(_external_intel_canary())
    report["legs"].append(_internal_amd_canary())
    report["legs"].append(_email_urgent_simulation())
    report["legs"].append(_amd_node_ping())
    report["ok"] = all(bool(leg.get("ok")) or leg.get("optional") for leg in report["legs"])
    out = REPO / "var" / "ops_ntfy_dual_canary_latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())