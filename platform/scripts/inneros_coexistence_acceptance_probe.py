#!/usr/bin/env python3
"""Prueba §14 (solo lectura): convivencia MCP + relevo Intel + servicios — sin tocar GPU/video."""

from __future__ import annotations

import json
import os
import socket
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

INTEL = os.getenv("INNEROS_INTEL_HOST", "192.168.1.4")
AMD = os.getenv("INNEROS_AMD_HOST", "192.168.1.5")
CORE = os.getenv("INNEROS_CORE_HOST", "192.168.1.3")
PROXMOX = os.getenv("INNEROS_PROXMOX_HOST", "192.168.1.2")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tcp(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _http_ok(url: str, timeout: float = 4.0) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return {"ok": r.status in {200, 301, 302}, "status": r.status, "url": url}
    except urllib.error.HTTPError as e:
        return {"ok": e.code in {200, 301, 302, 401, 403}, "status": e.code, "url": url}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200], "url": url}


def main() -> int:
    checks: list[dict[str, Any]] = []

    checks.append({"id": "mcp_intel_8102", "ok": _tcp(INTEL, 8102), "host": INTEL})
    checks.append({"id": "mongo_intel_27017", "ok": _tcp(INTEL, 27017), "host": INTEL})
    checks.append({"id": "owner_ops_8244", "ok": _tcp(INTEL, 8244), "host": INTEL})
    checks.append({"id": "ollama_intel_11434", "ok": _tcp(INTEL, 11434), "host": INTEL})
    checks.append({"id": "erp_https", **_http_ok("https://erp.pcdoctor.ai")})
    checks.append({"id": "inneros_core_ssh", "ok": _tcp(CORE, 22), "host": CORE})
    checks.append({"id": "proxmox_8006", "ok": _tcp(PROXMOX, 8006), "host": PROXMOX})
    checks.append({"id": "amd_ssh", "ok": _tcp(AMD, 22), "host": AMD})

    relief_path = os.getenv("INNEROS_RELIEF_STATE", "/home/rlopez/data/ralfia/relief-state.json")
    relief: dict[str, Any] = {"path": relief_path, "ok": False}
    if os.path.isfile(relief_path):
        try:
            relief = {**json.loads(open(relief_path, encoding="utf-8").read()), "ok": True, "path": relief_path}
        except Exception as e:
            relief["error"] = str(e)[:120]
    checks.append({"id": "inference_relief_state", **relief})

    passed = sum(1 for c in checks if c.get("ok"))
    out = {"at": _now(), "passed": passed, "total": len(checks), "checks": checks}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if passed >= 6 else 1


if __name__ == "__main__":
    sys.exit(main())