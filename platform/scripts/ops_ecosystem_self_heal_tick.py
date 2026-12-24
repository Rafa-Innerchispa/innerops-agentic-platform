#!/usr/bin/env python3
"""Periodic self-heal: ntfy writable, critical timers, fleet SHA pin probe, optional ntfy smoke."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

PLATFORM = Path(__file__).resolve().parents[1]


def _run(cmd: list[str], *, timeout: int = 120) -> dict[str, Any]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return {
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": (proc.stdout or "")[-2000:],
            "stderr": (proc.stderr or "")[-1000:],
        }
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:300]}


def _repair_ntfy_paths() -> dict[str, Any]:
    var_ntfy = PLATFORM / "var" / "ntfy"
    var_att = PLATFORM / "var" / "ntfy-attachments"
    for p in (var_ntfy, var_att):
        p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(var_ntfy, 0o755)
        os.chmod(var_att, 0o755)
        db = var_ntfy / "cache.db"
        if not db.exists():
            db.touch()
        os.chmod(db, 0o600)
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:200]}
    restart = _run(["systemctl", "--user", "restart", "inneros-ntfy.service"], timeout=30)
    import time

    time.sleep(2.0)
    probe = _run(
        [
            "curl",
            "-sS",
            "-o",
            "/dev/null",
            "-w",
            "%{http_code}",
            "-X",
            "POST",
            "http://127.0.0.1:2586/ralfia-owner-ops",
            "-d",
            "inneros-self-heal-probe",
        ],
        timeout=15,
    )
    code = (probe.get("stdout") or "").strip()
    return {
        "ok": restart.get("ok") and code in {"200", "201"},
        "restart": restart,
        "probe_http": code,
    }


def main() -> int:
    from inneros_core_runtime import ops_node_load_balancer as lb
    from inneros_core_runtime import ops_owner_critical_timers as oct

    balance = lb.balance_cycle(dry_run=False)
    snap = balance.get("snapshot") or {}

    report: dict[str, Any] = {
        "node": os.getenv("INNEROS_NODE_ROLE", "intel"),
        "load_snapshot": snap,
        "load_balance": balance,
        "timers": oct.audit_critical_user_timers(),
        "ntfy": _repair_ntfy_paths(),
    }
    issues = report["timers"].get("issues") or []
    if issues:
        cmd = (report["timers"].get("recommended_action") or "").split()
        if len(cmd) >= 4:
            report["timer_enable"] = _run(cmd[:12])

    fleet_allowed = os.getenv("INNEROS_ECOSYSTEM_SELF_HEAL_FLEET", "1").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    if snap.get("defer_heavy"):
        report["fleet_sync"] = {
            "ok": True,
            "skipped": True,
            "reason": "load_or_swap_pressure",
            "load_1": snap.get("load_1"),
            "swap_used_ratio": snap.get("swap_used_ratio"),
        }
    elif fleet_allowed:
        fleet = PLATFORM / "scripts" / "sync_platform_fleet_from_main.sh"
        if fleet.is_file():
            report["fleet_sync"] = _run(["bash", str(fleet)], timeout=600)

    ok = bool(report["ntfy"].get("ok")) and bool(report["timers"].get("ok"))
    report["ok"] = ok
    out_path = PLATFORM / "var" / "evidence"
    out_path.mkdir(parents=True, exist_ok=True)
    stamp = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).strftime(
        "%Y%m%dT%H%M%SZ"
    )
    (out_path / f"ops_ecosystem_self_heal_{stamp}.json").write_text(
        json.dumps(report, indent=2, default=str),
        encoding="utf-8",
    )
    print(json.dumps(report, indent=2, default=str))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())