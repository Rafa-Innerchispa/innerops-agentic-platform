"""Controlled, reversible fault injection for the demo.

Everything here is bounded in time/size and reversible by `remediate()`.
It creates REAL load so the telemetry collector reports REAL alerts.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

STATE_FILE = Path(os.environ.get("FLASHOPS_FAULT_STATE", "/tmp/flashops_fault.json"))
BURN_SECONDS = int(os.environ.get("FLASHOPS_BURN_SECONDS", "120"))
BURN_PROCS = int(os.environ.get("FLASHOPS_BURN_PROCS", "14"))
FILL_MB = int(os.environ.get("FLASHOPS_FILL_MB", "900"))
FILL_PATH = Path(
    os.environ.get("FLASHOPS_FILL_PATH", str(Path.home() / "flashops-fill.bin"))
)
DISK_PATH = os.environ.get("FLASHOPS_DISK_PATH", "/")

_pids: list[int] = []


def _burner() -> None:
    end = time.time() + BURN_SECONDS
    x = 0.0
    while time.time() < end:
        for _ in range(200_000):
            x = x * 1.0000001 + 0.000001
    return


def start() -> dict:
    """Start bounded CPU burn + disk fill. Idempotent-ish; returns state."""
    stop()
    procs = []
    for _ in range(BURN_PROCS):
        p = subprocess.Popen(
            ["python3", "-c", "import time\nend=time.time()+%d\nx=0.0\nwhile time.time()<end:\n    x=x*1.0000001+1e-6\n" % BURN_SECONDS],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        procs.append(p.pid)
    _pids.extend(procs)

    filled = 0
    try:
        with open(FILL_PATH, "wb") as fh:
            chunk = b"\0" * (8 * 1024 * 1024)
            for _ in range(max(1, FILL_MB // 8)):
                fh.write(chunk)
                filled += 8
    except Exception:
        pass

    info = {
        "started_at": time.time(),
        "burn_pids": procs,
        "burn_seconds": BURN_SECONDS,
        "fill_mb": filled,
        "fill_path": str(FILL_PATH),
    }
    try:
        STATE_FILE.write_text(str(info), encoding="utf-8")
    except Exception:
        pass
    return info


def stop() -> dict:
    """Kill burners and remove the fill file."""
    killed = 0
    for pid in list(_pids):
        try:
            os.kill(pid, signal.SIGKILL)
            killed += 1
        except Exception:
            pass
    _pids.clear()

    removed = False
    try:
        if FILL_PATH.exists():
            FILL_PATH.unlink()
            removed = True
    except Exception:
        pass

    try:
        if STATE_FILE.exists():
            STATE_FILE.unlink()
    except Exception:
        pass
    return {"killed": killed, "fill_removed": removed}


def status() -> dict:
    alive = 0
    for pid in list(_pids):
        try:
            os.kill(pid, 0)
            alive += 1
        except Exception:
            pass
    return {
        "active": alive > 0 or FILL_PATH.exists(),
        "burners_alive": alive,
        "fill_present": FILL_PATH.exists(),
        "fill_gb": round(FILL_PATH.stat().st_size / 1e9, 2) if FILL_PATH.exists() else 0,
    }


def disk_free_gb(path: str | None = None) -> float:
    try:
        return round(shutil.disk_usage(path or DISK_PATH).free / 1e9, 1)
    except Exception:
        return 0.0
