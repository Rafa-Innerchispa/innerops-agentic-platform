"""Read-only inventory of ERP-ish VMs/containers on Intel without sudo."""

from __future__ import annotations

import shutil
import subprocess
from typing import Any


def _run(argv: list[str], timeout: int = 8) -> dict[str, Any]:
    if not shutil.which(argv[0]):
        return {"ok": False, "error": "missing_bin", "cmd": argv[0]}
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
        return {
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": (proc.stdout or "")[:4000],
            "stderr": (proc.stderr or "")[:400],
            "cmd": argv[0],
        }
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:200], "cmd": argv[0]}


def inventory() -> dict[str, Any]:
    docker = _run(["docker", "ps", "--format", "{{.Names}}\t{{.Status}}\t{{.Ports}}"])
    compose = _run(["docker", "compose", "ls"])
    virsh = _run(["virsh", "list", "--all"])
    lxc = _run(["lxc", "list", "--format", "csv", "-c", "n,s"])
    return {
        "ok": True,
        "docker_ps": docker,
        "compose": compose,
        "virsh": virsh,
        "lxc": lxc,
        "note": "No sudo. Empty virsh/lxc is expected without libvirt privileges.",
    }
