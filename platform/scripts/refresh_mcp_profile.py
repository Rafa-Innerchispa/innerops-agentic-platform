#!/usr/bin/env python3
"""Refresh only MCP when effective code/config changes, preserving live sessions."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLATFORM))


def systemctl(*args: str) -> str:
    result = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=45)
    if result.returncode:
        raise RuntimeError("MCP service operation failed: " + args[0])
    return result.stdout.strip()


def fingerprint(platform: Path, service: dict, installation: dict | None) -> str:
    files = set((platform / "inneros_core_runtime").rglob("*.py"))
    files.add(platform / "scripts/run_mcp_runtime.py")
    for key in ("FragmentPath", "DropInPaths"):
        files.update(Path(p) for p in service.get(key, "").split() if p)
    if installation:
        files.add(platform.parent / "var/atlas-lighting-mcp/installation.json")
        files.add(Path(installation["module"]))
    digest = hashlib.sha256(json.dumps(service, sort_keys=True).encode())
    for file in sorted(files):
        digest.update(str(file).encode())
        digest.update(file.read_bytes())
    return digest.hexdigest()


def ready(port: int, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            request = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", headers={"Accept": "application/json, text/event-stream"})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request, timeout=2) as response:
                if response.status == 200:
                    return
        except urllib.error.HTTPError as exc:
            # Authentication is deliberately not bypassed for a readiness probe.
            if exc.code in (401, 405, 406):
                return
        except (OSError, TimeoutError):
            pass
        time.sleep(0.5)
    raise RuntimeError("MCP did not become ready after refresh")


def refresh(platform: Path, *, control=systemctl, probe=ready) -> dict:
    from inneros_core_runtime.mcp_profile_extensions import lighting_installation
    installation = lighting_installation(platform)  # fail before restarting on corrupt release
    unit = "ralfia-mcp-profile@chatgpt_compact.service"
    if control("show", unit, "--property=LoadState", "--value") == "not-found":
        if installation:
            raise RuntimeError("Installed lighting extension requires the compact MCP unit")
        unit = "ralfia-mcp.service"
    if installation and control("show", unit, "--property=UnitFileState", "--value") != "enabled":
        control("enable", unit)  # persist across host reboot; do not enable other profiles
    config = dict(line.split("=", 1) for line in control(
        "show", unit, "--property=FragmentPath,DropInPaths,ExecStart,WorkingDirectory"
    ).splitlines() if "=" in line)
    if installation and not any(name in config.get("ExecStart", "") for name in ("run_mcp_runtime.py", "run_lighting_mcp.py")):
        raise RuntimeError("Compact MCP unit does not use the extension-aware launcher")
    # systemctl ExecStart also includes PID/timestamps in its formatted value;
    # these are deliberately excluded. Unit files capture actual launch changes.
    config.pop("ExecStart", None)
    current = fingerprint(platform, config, installation)
    state_dir = platform.parent / "var/mcp-profile-state"
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    state = state_dir / (unit + ".json")
    lock = state_dir / (unit + ".lock")
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        previous = json.loads(state.read_text()) if state.exists() else {}
        active = control("show", unit, "--property=ActiveState", "--value") == "active"
        changed = not active or previous.get("fingerprint") != current
        port = 8112 if "@chatgpt_compact" in unit else 8102
        if changed:
            control("restart", unit)
        try:
            probe(port)
        except RuntimeError:
            if changed:
                raise
            # An active PID is not proof of a responsive MCP. Recover a hung
            # compact server once, rather than reporting a successful sync.
            control("restart", unit)
            changed = True
            probe(port)
        if changed:
            temporary = state.with_suffix(".tmp")
            temporary.write_text(json.dumps({"fingerprint": current, "unit": unit}) + "\n")
            temporary.chmod(0o600)
            os.replace(temporary, state)
    return {"ok": True, "unit": unit, "restarted": changed,
            "lighting_installed": installation is not None}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        print(json.dumps(refresh(PLATFORM)))
    except Exception as exc:
        # No credential, unit contents, or request headers in logs.
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        raise SystemExit(1)
