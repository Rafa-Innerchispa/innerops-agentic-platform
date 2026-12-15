"""Real host telemetry collectors for FlashOps (no cloud, no synthetic-only)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request


def _run(cmd: list[str], timeout: float = 4.0) -> str:
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
        return (out.stdout or "") + (out.stderr or "")
    except Exception:
        return ""


def _load_avg() -> tuple[float, int]:
    try:
        with open("/proc/loadavg", encoding="utf-8") as fh:
            one = float(fh.read().split()[0])
        return one, os.cpu_count() or 1
    except Exception:
        return 0.0, os.cpu_count() or 1


def _cpu_pct(sample_s: float = 0.35) -> float:
    """Instantaneous CPU utilization from /proc/stat (two samples)."""

    def snap() -> tuple[int, int]:
        with open("/proc/stat", encoding="utf-8") as fh:
            parts = fh.readline().split()[1:]
        vals = [int(v) for v in parts]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        return idle, total

    try:
        i1, t1 = snap()
        time.sleep(sample_s)
        i2, t2 = snap()
        dt = t2 - t1
        di = i2 - i1
        if dt <= 0:
            return 0.0
        return round(100.0 * (1 - di / dt), 1)
    except Exception:
        return 0.0


def _meminfo() -> dict[str, int]:
    info: dict[str, int] = {}
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                key, _, rest = line.partition(":")
                info[key.strip()] = int(rest.strip().split()[0])
    except Exception:
        pass
    return info


def _disk(path: str = "/") -> dict[str, float]:
    try:
        u = shutil.disk_usage(path)
        return {
            "total_gb": round(u.total / 1e9, 1),
            "used_gb": round(u.used / 1e9, 1),
            "free_gb": round(u.free / 1e9, 2),
            "pct": round(100 * u.used / u.total, 1),
        }
    except Exception:
        return {}


def _failed_auth_15m() -> int:
    txt = _run(
        ["journalctl", "-u", "ssh", "-u", "sshd", "--since", "-15min", "--no-pager"],
        timeout=6,
    )
    if not txt:
        txt = _run(["grep", "-c", "Failed password", "/var/log/auth.log"], timeout=3)
    return txt.lower().count("failed password")


def _docker_health() -> list[dict[str, str]]:
    txt = _run(["docker", "ps", "--format", "{{.Names}}\t{{.Status}}"], timeout=5)
    rows = []
    for line in txt.strip().splitlines():
        if "\t" in line:
            name, status = line.split("\t", 1)
            rows.append({"name": name.strip(), "status": status.strip()})
    return rows


def _vllm_health() -> dict[str, object]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/v1/models", timeout=4) as resp:
            data = json.load(resp)
        model = (data.get("data") or [{}])[0].get("id", "unknown")
        return {"ok": True, "model": model}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120]}


def collect(baseline: dict | None = None, with_cpu: bool = True) -> dict[str, object]:
    """Collect a real telemetry snapshot + derived alerts.

    When `baseline` is given, alerts include baseline-relative anomalies
    (CPU delta, disk consumption), which is how the demo detects a real
    injected fault without waiting for absolute thresholds.
    """
    host = socket.gethostname()
    load1, cores = _load_avg()
    cpu = _cpu_pct() if with_cpu else None
    mem = _meminfo()
    mem_total = mem.get("MemTotal", 0) or 1
    mem_avail = mem.get("MemAvailable", 0)
    mem_pct = round(100 * (mem_total - mem_avail) / mem_total, 1)
    disk = _disk("/")
    auth_fail = _failed_auth_15m()
    docker = _docker_health()
    vllm = _vllm_health()

    alerts: list[dict[str, object]] = []
    now = time.time()

    def add(signal: str, severity: str, message: str, **tags: object) -> None:
        alerts.append(
            {
                "ts": now,
                "host": host,
                "source": tags.pop("source", "host"),
                "severity": severity,
                "signal": signal,
                "message": message,
                "tags": {k: str(v) for k, v in tags.items()},
            }
        )

    load_ratio = load1 / cores if cores else 0
    if load_ratio >= 0.85:
        add("cpu_load", "critical", f"load1 {load1:.2f} on {cores} cores ({load_ratio:.0%})")
    elif load_ratio >= 0.55:
        add("cpu_load", "warning", f"load1 {load1:.2f} on {cores} cores ({load_ratio:.0%})")

    if cpu is not None:
        if cpu >= 90:
            add("cpu_utilization", "critical", f"CPU {cpu}% busy")
        elif cpu >= 70:
            add("cpu_utilization", "warning", f"CPU {cpu}% busy")

    if mem_pct >= 90:
        add("memory", "critical", f"memory {mem_pct}% used")
    elif mem_pct >= 85:
        add("memory", "warning", f"memory {mem_pct}% used")

    disk_pct = float(disk.get("pct", 0))
    if disk_pct >= 88:
        add("disk_usage", "critical", f"root disk {disk_pct}% used", mount="/")
    elif disk_pct >= 80:
        add("disk_usage", "warning", f"root disk {disk_pct}% used", mount="/")

    if baseline:
        b_cpu = baseline.get("cpu_pct")
        if cpu is not None and b_cpu is not None and cpu - float(b_cpu) >= 20:
            add(
                "cpu_anomaly",
                "critical" if cpu - float(b_cpu) >= 40 else "warning",
                f"CPU {float(b_cpu):.0f}% → {cpu}% (+{cpu - float(b_cpu):.0f} pts vs baseline)",
                source="baseline",
            )
        b_free = (baseline.get("disk") or {}).get("free_gb")
        if b_free is not None and disk.get("free_gb") is not None:
            delta_mb = (float(b_free) - float(disk["free_gb"])) * 1024
            if delta_mb >= 200:
                add(
                    "disk_growth",
                    "critical" if delta_mb >= 700 else "warning",
                    f"{delta_mb:.0f} MB consumed on / since baseline",
                    source="baseline",
                    mount="/",
                )
        b_load = baseline.get("load1")
        if b_load is not None and load1 - float(b_load) >= max(2.0, cores * 0.4):
            add(
                "load_spike",
                "warning",
                f"load1 {float(b_load):.2f} → {load1:.2f}",
                source="baseline",
            )

    if auth_fail >= 5:
        add("auth_failure", "critical", f"{auth_fail} failed SSH auth in 15m", source="journal")
    elif auth_fail >= 1:
        add("auth_failure", "warning", f"{auth_fail} failed SSH auth in 15m", source="journal")

    for row in docker:
        low = row["status"].lower()
        if "unhealthy" in low or "restarting" in low or "exited" in low:
            add("container", "critical", f"{row['name']} {row['status']}", source="docker")

    if not vllm.get("ok"):
        add("inference", "warning", "local vLLM endpoint unreachable", source="vllm")

    if not alerts:
        add("heartbeat", "info", "all host signals within thresholds")

    metrics = {
        "load1": round(load1, 2),
        "cores": cores,
        "cpu_pct": cpu,
        "mem_pct": mem_pct,
        "disk": disk,
        "auth_failures_15m": auth_fail,
        "containers": len(docker),
        "vllm": vllm,
    }
    return {"host": host, "collected_at": now, "metrics": metrics, "alerts": alerts}
