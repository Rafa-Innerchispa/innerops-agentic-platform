#!/usr/bin/env python3
"""Fleet inventory for Intel/AMD coding stack (ops_78b2bac33edd). Reuse before install."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _run(cmd: list[str], timeout: int = 15) -> dict:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return {"ok": proc.returncode == 0, "stdout": (proc.stdout or "").strip()[:2000], "stderr": (proc.stderr or "").strip()[:500]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _tcp_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _systemd_active(unit: str) -> str:
    r = _run(["systemctl", "--user", "is-active", unit])
    return r.get("stdout") or "unknown"


def main() -> int:
    host = socket.gethostname()
    arch = os.uname().machine

    opencode_bin = shutil.which("opencode") or os.path.expanduser("~/.opencode/bin/opencode")
    opencode_ver = _run([opencode_bin, "--version"]) if Path(opencode_bin).exists() else {"ok": False}

    inventory = {
        "task_id": "ops_78b2bac33edd",
        "host": host,
        "arch": arch,
        "node_role": "intel" if arch == "x86_64" else "unknown",
        "kubernetes": {
            "kubectl_client": _run(["kubectl", "version", "--client"]).get("stdout", ""),
            "cluster_reachable": _run(["kubectl", "cluster-info"], timeout=5).get("ok", False),
        },
        "code_server": {"binary": shutil.which("code-server") or "", "installed": bool(shutil.which("code-server"))},
        "opencode": {
            "binary": opencode_bin,
            "installed": Path(opencode_bin).exists(),
            "version": opencode_ver.get("stdout"),
            "service_port": int(os.getenv("INNEROS_OPENCODE_PORT", "8787")),
            "proxy_lan_port": int(os.getenv("INNEROS_OPENCODE_PROXY_PORT", "8788")),
        },
        "vllm_amd_tunnel": {
            "local_url": "http://127.0.0.1:18000",
            "tunnel_unit": _systemd_active("inneros-amd-vllm-tunnel.service"),
            "models_reachable": _tcp_open("127.0.0.1", 18000),
        },
        "dev_swarm": {
            "ag25_cycle_unit": _systemd_active("inneros-ag25-project-cycle.service"),
            "capacity_governor": _systemd_active("ralfia-capacity-governor.service"),
        },
        "mcp_gateway": {
            "router_8250": _tcp_open("127.0.0.1", 8250),
            "compact_8112": _tcp_open("127.0.0.1", 8112),
            "canonical_8102": _tcp_open("127.0.0.1", 8102),
            "browser_fastapi_8101": _tcp_open("127.0.0.1", 8101),
        },
        "playwright": {},
        "bolt_diy_studio": {"loopback_8771": _tcp_open("127.0.0.1", 8771), "unit": _systemd_active("inneros-bolt-diy.service")},
        "flashops_nexus_lane": {
            "fireworks_key_present": bool(os.getenv("FIREWORKS_API_KEY", "").strip()),
            "note": "Nexus profile disabled without owner key; no external credits spent",
        },
        "reconcile_ops_cee6f8dd8599": {
            "action": "git restore platform/scripts — CRLF-only false positive, not merging 000e150c",
            "merged": False,
        },
    }

    for label, py in (
        ("platform_venv", ROOT / "venv" / "bin" / "python3"),
        ("inneros_core_venv", Path("/home/rlopez/inneros/inneros_core/platform/venv/bin/python3")),
    ):
        if py.exists():
            pw = _run([str(py), "-c", "import playwright; print('ok')"])
            inventory["playwright"][label] = {"ok": pw.get("ok"), "detail": pw.get("stdout") or pw.get("stderr")}
        else:
            inventory["playwright"][label] = {"ok": False, "detail": "venv missing"}

    print(json.dumps(inventory, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())