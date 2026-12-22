#!/usr/bin/env python3
"""Rebind InnerOS MongoDB Docker publish from 0.0.0.0 to loopback + LAN IP only.

Safe for Intel (AMD sync via 192.168.1.4) and idempotent on Vultr when no mongo runs.
Does not touch database files (reuses volume mongodb_data).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

COMPOSE_REL = Path("platform/deploy/mongo/docker-compose.mongo-lan.yml")
DEFAULT_LAN_IP = "192.168.1.4"


def run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, text=True, capture_output=True, check=check)


def mongo_publish_hosts() -> list[str]:
    try:
        out = run(["docker", "inspect", "mongodb", "-f", "{{json .NetworkSettings.Ports}}"]).stdout
    except subprocess.CalledProcessError:
        return []
    ports = json.loads(out or "{}")
    bindings = ports.get("27017/tcp") or []
    return sorted({b.get("HostIp") or "" for b in bindings})


def docker_recreate_intel(lan_ip: str, compose_path: Path) -> dict:
    env = {**os.environ, "MONGO_LAN_BIND_IP": lan_ip}
    before = mongo_publish_hosts()
    run(["docker", "stop", "mongodb"], check=False)
    run(["docker", "rm", "mongodb"], check=False)
    up = run(
        ["docker", "compose", "-f", str(compose_path), "up", "-d"],
        check=False,
    )
    if up.returncode:
        raise RuntimeError(f"docker compose up failed: {up.stderr.strip()}")
    after = mongo_publish_hosts()
    ok_local = run(
        [
            "python3",
            "-c",
            "import pymongo; pymongo.MongoClient('mongodb://127.0.0.1:27017/',serverSelectionTimeoutMS=5000).admin.command('ping'); print('ping_ok')",
        ],
        check=False,
    )
    return {
        "before_host_ips": before,
        "after_host_ips": after,
        "local_ping": ok_local.stdout.strip() if ok_local.returncode == 0 else ok_local.stderr.strip(),
        "lan_bind_ip": lan_ip,
    }


def patch_compose_files_under(root: Path) -> list[str]:
    """Ensure any mongo port publish in /opt compose uses loopback, not 0.0.0.0."""
    changed: list[str] = []
    patterns = [
        (re.compile(r"0\.0\.0\.0:27017:27017"), "127.0.0.1:27017:27017"),
        (re.compile(r'(?<![0-9.])"27017:27017"'), '"127.0.0.1:27017:27017"'),
        (re.compile(r"(?<![0-9.])'27017:27017'"), "'127.0.0.1:27017:27017'"),
    ]
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix not in {".yml", ".yaml"}:
            continue
        if "mongo" not in path.read_text(encoding="utf-8", errors="ignore").lower():
            continue
        text = path.read_text(encoding="utf-8")
        new = text
        for rx, repl in patterns:
            new = rx.sub(repl, new)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed.append(str(path))
    return changed


def vultr_ufw_harden() -> str:
    """Allow SSH/HTTP/S; deny Mongo if ever published. Idempotent."""
    rules = [
        ["ufw", "default", "deny", "incoming"],
        ["ufw", "default", "allow", "outgoing"],
        ["ufw", "allow", "22/tcp"],
        ["ufw", "allow", "80/tcp"],
        ["ufw", "allow", "443/tcp"],
        # Hikvision ISUP (Access One / gateway edge)
        ["ufw", "allow", "7661/tcp"],
        ["ufw", "deny", "27017/tcp"],
    ]
    for cmd in rules:
        run(cmd, check=False)
    enable = run(["ufw", "--force", "enable"], check=False)
    status = run(["ufw", "status", "numbered"], check=False)
    return (enable.stdout or enable.stderr or "") + (status.stdout or "")


def main() -> int:
    target = (sys.argv[1] if len(sys.argv) > 1 else "intel").lower()
    report: dict = {"ok": True, "target": target}

    if target == "intel":
        compose_override = os.getenv("INNEROS_MONGO_COMPOSE", "").strip()
        compose_src = (
            Path(compose_override) if compose_override else Path(__file__).resolve().parents[2] / COMPOSE_REL
        )
        if not compose_src.is_file():
            print(json.dumps({"ok": False, "error": "compose_missing", "path": str(compose_src)}))
            return 1
        lan_ip = os.getenv("MONGO_LAN_BIND_IP", DEFAULT_LAN_IP)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "docker-compose.mongo-lan.yml"
            dest.write_text(compose_src.read_text(encoding="utf-8"), encoding="utf-8")
            report["mongo"] = docker_recreate_intel(lan_ip, dest)
        if "0.0.0.0" in report["mongo"].get("after_host_ips", []):
            report["ok"] = False
            report["error"] = "still_bound_public"
    elif target == "vultr":
        report["mongo_publish"] = mongo_publish_hosts() or "no_mongodb_container"
        report["compose_patches"] = patch_compose_files_under(Path("/opt"))
        report["ufw"] = vultr_ufw_harden()
        listen = run(["ss", "-lntp"], check=False)
        report["listen_27017"] = [
            line for line in (listen.stdout or "").splitlines() if "27017" in line
        ]
    else:
        print(json.dumps({"ok": False, "error": "unknown_target", "target": target}))
        return 1

    print(json.dumps(report, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())