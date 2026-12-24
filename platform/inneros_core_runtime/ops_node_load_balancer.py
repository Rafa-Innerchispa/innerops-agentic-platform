"""Read-only + bounded rebalance for Intel/AMD under memory pressure.

Does not stop Mongo, HA, vLLM, or ComfyUI — defers heavy sync and recycles
leaky long-lived MCP profile processes when RSS exceeds a threshold.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

# chatgpt_compact MCP held ~1.9GiB RSS after ~36h (Dec 2026 Intel incident)
MCP_PROFILE_MAX_BYTES = int(os.getenv("INNEROS_MCP_PROFILE_MAX_RSS_BYTES", str(1_200_000_000)))
LOAD_DEFER_1M = float(os.getenv("INNEROS_LOAD_DEFER_1M", "6.0"))
SWAP_USED_DEFER_RATIO = float(os.getenv("INNEROS_SWAP_DEFER_RATIO", "0.85"))


def _run(cmd: list[str], *, timeout: int = 60) -> dict[str, Any]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return {
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "")[-500:],
        }
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:200]}


def load_snapshot() -> dict[str, Any]:
    uptime = _run(["uptime"])
    free = _run(["free", "-b"])
    load_1 = load_5 = load_15 = 0.0
    if uptime.get("ok"):
        m = re.search(r"load average:\s*([\d,]+),\s*([\d,]+),\s*([\d,]+)", uptime["stdout"])
        if m:
            load_1 = float(m.group(1).replace(",", "."))
            load_5 = float(m.group(2).replace(",", "."))
            load_15 = float(m.group(3).replace(",", "."))
    mem_total = mem_avail = swap_total = swap_used = 0
    if free.get("ok"):
        for line in free["stdout"].splitlines():
            if line.startswith("Mem:"):
                parts = line.split()
                if len(parts) >= 7:
                    mem_total, mem_avail = int(parts[1]), int(parts[6])
            if line.startswith("Swap:"):
                parts = line.split()
                if len(parts) >= 3:
                    swap_total, swap_used = int(parts[1]), int(parts[2])
    swap_ratio = (swap_used / swap_total) if swap_total else 0.0
    nproc = 8
    n = _run(["nproc"])
    if n.get("ok") and n["stdout"].isdigit():
        nproc = int(n["stdout"])
    return {
        "ok": True,
        "load_1": load_1,
        "load_5": load_5,
        "load_15": load_15,
        "nproc": nproc,
        "mem_total_bytes": mem_total,
        "mem_available_bytes": mem_avail,
        "swap_total_bytes": swap_total,
        "swap_used_bytes": swap_used,
        "swap_used_ratio": round(swap_ratio, 3),
        "defer_heavy": load_1 >= LOAD_DEFER_1M or swap_ratio >= SWAP_USED_DEFER_RATIO,
        "uptime_line": uptime.get("stdout", "")[:120],
    }


def _mcp_profile_units() -> list[str]:
    return [
        "ralfia-mcp-profile@chatgpt_compact.service",
        "ralfia-mcp-profile@ide_ops.service",
        "ralfia-mcp-profile@quoteops.service",
    ]


def rebalance_mcp_profiles(*, dry_run: bool = False) -> dict[str, Any]:
    """Restart bounded MCP profile units whose MemoryCurrent exceeds threshold."""
    actions: list[dict[str, Any]] = []
    for unit in _mcp_profile_units():
        show = _run(
            ["systemctl", "--user", "show", unit, "-p", "MemoryCurrent,MainPID,ActiveState", "--value"],
            timeout=15,
        )
        if not show.get("ok") or not show.get("stdout"):
            continue
        lines = [ln.strip() for ln in show["stdout"].splitlines() if ln.strip()]
        if len(lines) < 3:
            continue
        try:
            mem = int(lines[0])
            pid = int(lines[1])
            active = lines[2]
        except (ValueError, IndexError):
            continue
        if active != "active" or mem < MCP_PROFILE_MAX_BYTES:
            continue
        entry = {"unit": unit, "pid": pid, "memory_bytes": mem, "restarted": False}
        if not dry_run:
            restart = _run(["systemctl", "--user", "restart", unit], timeout=90)
            entry["restarted"] = bool(restart.get("ok"))
            entry["restart"] = restart
        actions.append(entry)
    return {"ok": True, "dry_run": dry_run, "threshold_bytes": MCP_PROFILE_MAX_BYTES, "actions": actions}


def balance_cycle(*, dry_run: bool = False) -> dict[str, Any]:
    snap = load_snapshot()
    out: dict[str, Any] = {"snapshot": snap, "dry_run": dry_run}
    if not dry_run:
        out["mcp_rebalance"] = rebalance_mcp_profiles(dry_run=False)
    else:
        out["mcp_rebalance"] = rebalance_mcp_profiles(dry_run=True)
    return out


def write_evidence(report: dict[str, Any], platform_root: Path | None = None) -> Path:
    root = platform_root or Path(__file__).resolve().parents[1]
    out_dir = root / "var" / "evidence"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).strftime(
        "%Y%m%dT%H%M%SZ"
    )
    path = out_dir / f"ops_node_load_balancer_{stamp}.json"
    path.write_text(__import__("json").dumps(report, indent=2, default=str), encoding="utf-8")
    return path