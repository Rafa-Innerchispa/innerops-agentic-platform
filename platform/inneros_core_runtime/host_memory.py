"""Presión de RAM/swap del host (Intel) para backpressure de relevo.

No sustituye gpu_capacity_state: solo dice si este nodo puede aceptar más
inferencia de relevo sin empujar más swap.
"""

from __future__ import annotations

import os
from typing import Any

MEMINFO_PATH = "/proc/meminfo"


def read_host_meminfo(path: str | None = None) -> dict[str, int]:
    """Valores en KiB: MemTotal, MemAvailable, SwapTotal, SwapFree."""
    target = path or os.getenv("INNEROS_MEMINFO_PATH", MEMINFO_PATH)
    out: dict[str, int] = {}
    try:
        with open(target, encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 2:
                    continue
                key = parts[0].rstrip(":")
                try:
                    out[key] = int(parts[1])
                except ValueError:
                    continue
    except OSError:
        return {}
    return out


def intel_memory_pressure(meminfo: dict[str, int] | None = None) -> dict[str, Any]:
    """True si swap o MemAvailable cruzan umbral (fail-closed para relevo)."""
    info = meminfo if meminfo is not None else read_host_meminfo()
    swap_total = int(info.get("SwapTotal") or 0)
    swap_free = int(info.get("SwapFree") or 0)
    mem_avail = int(info.get("MemAvailable") or 0)
    swap_used = max(0, swap_total - swap_free)
    ratio = (swap_used / swap_total) if swap_total > 0 else 0.0
    try:
        max_ratio = float(os.getenv("INNEROS_INTEL_SWAP_PRESSURE_RATIO", "0.5"))
    except ValueError:
        max_ratio = 0.5
    try:
        min_avail_mib = int(os.getenv("INNEROS_INTEL_MEM_AVAILABLE_MIN_MIB", "2048"))
    except ValueError:
        min_avail_mib = 2048
    avail_mib = mem_avail / 1024.0
    swap_hot = swap_total > 0 and ratio >= max_ratio
    ram_hot = mem_avail > 0 and avail_mib < min_avail_mib
    under = bool(swap_hot or ram_hot)
    reason = ""
    if swap_hot:
        reason = "intel_swap_pressure"
    elif ram_hot:
        reason = "intel_mem_available_low"
    return {
        "ok": True,
        "under_pressure": under,
        "swap_used_ratio": round(ratio, 4),
        "swap_used_kib": swap_used,
        "swap_total_kib": swap_total,
        "mem_available_mib": round(avail_mib, 1),
        "reason": reason,
    }
