#!/usr/bin/env python3
"""Edge hardening for InnerOS market exposure (Vultr public + Intel homelab).

- Vultr (root): UFW deny DB/admin ports; DOCKER-USER allow only 80/443 (+ LAN/docker).
- Intel (docker group): re-publish selected dev containers to 127.0.0.1 (+ LAN IP for DB).
- Intel (sudo): optional UFW + DOCKER-USER LAN-only — skipped if not root.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

COMMENT = "inneros-edge-hardening"
LAN_CIDR = os.getenv("INNEROS_LAN_CIDR", "192.168.1.0/24")
LAN_IP = os.getenv("INNEROS_LAN_IP", "192.168.1.4")

INTEL_REBINDS: dict[str, list[str]] = {
    # name -> docker -p arguments (container port fixed in image)
    "portainer": ["127.0.0.1:9000:9000"],
    "open-webui": ["127.0.0.1:3000:8080"],
    "open_webui_sandbox_intel": ["127.0.0.1:3002:8080"],
    "open-terminal": ["127.0.0.1:8010:8000"],
    "anythingllm": ["127.0.0.1:3001:3001"],
    "whisper-service": ["127.0.0.1:9001:9000"],
    "qdrant": ["127.0.0.1:6333:6333", f"{LAN_IP}:6333:6333"],
    "postgres": ["127.0.0.1:5432:5432", f"{LAN_IP}:5432:5432"],
    "ralphi-postgres": ["127.0.0.1:5433:5432", f"{LAN_IP}:5433:5432"],
    "n8n": ["127.0.0.1:5678:5678"],
    "evolution_api": ["127.0.0.1:8082:8080", f"{LAN_IP}:8082:8080"],
}

VULTR_UFW_DENY_PORTS = (
    27017,
    5432,
    5433,
    6333,
    6379,
    5678,
    8168,
    9000,
    9001,
    8010,
    3000,
    3001,
    3002,
    8082,
)


def run(cmd: list[str], *, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, text=True, capture_output=True, check=check)


def docker_inspect(name: str) -> dict[str, Any]:
    p = run(["docker", "inspect", name])
    if p.returncode != 0:
        raise RuntimeError(f"inspect {name}: {p.stderr.strip()}")
    return json.loads(p.stdout)[0]


def recreate_with_ports(name: str, publish: list[str], *, dry_run: bool) -> dict[str, Any]:
    before = docker_inspect(name)
    if dry_run:
        return {"name": name, "dry_run": True, "publish": publish}
    cfg = before["Config"]
    host = before["HostConfig"]
    run(["docker", "stop", name], check=False)
    run(["docker", "rm", name], check=False)
    cmd = [
        "docker",
        "run",
        "-d",
        "--name",
        name,
        "--restart",
        (host.get("RestartPolicy") or {}).get("Name") or "unless-stopped",
    ]
    net = host.get("NetworkMode") or "bridge"
    if net and net != "default":
        cmd.extend(["--network", net])
    for p in publish:
        cmd.extend(["-p", p])
    for bind in host.get("Binds") or []:
        cmd.extend(["-v", bind])
    for env in cfg.get("Env") or []:
        cmd.extend(["-e", env])
    image = cfg.get("Image") or before.get("Image", "")
    cmd.append(image)
    if cfg.get("Cmd"):
        cmd.extend(cfg["Cmd"])
    up = run(cmd)
    if up.returncode:
        raise RuntimeError(f"recreate {name}: {up.stderr.strip()}")
    return {"name": name, "new_id": up.stdout.strip()[:12], "publish": publish}


def intel_docker_rebind(*, dry_run: bool) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for name, pubs in INTEL_REBINDS.items():
        chk = run(["docker", "inspect", name], check=False)
        if chk.returncode != 0:
            out.append({"name": name, "skipped": "not_running"})
            continue
        try:
            out.append(recreate_with_ports(name, pubs, dry_run=dry_run))
        except Exception as exc:  # noqa: BLE001
            out.append({"name": name, "error": str(exc)})
    return out


def _iptables(args: list[str]) -> subprocess.CompletedProcess[str]:
    return run(["iptables", *args], check=False)


def _has_inneros_docker_user_rules() -> bool:
    p = _iptables(["-S", "DOCKER-USER"])
    return COMMENT in (p.stdout or "")


def apply_docker_user_rules_vultr() -> list[str]:
    if _has_inneros_docker_user_rules():
        return ["already_applied"]
    specs = [
        ["-I", "DOCKER-USER", "-m", "conntrack", "--ctstate", "RELATED,ESTABLISHED", "-j", "RETURN", "-m", "comment", "--comment", COMMENT],
        ["-I", "DOCKER-USER", "-i", "lo", "-j", "RETURN", "-m", "comment", "--comment", COMMENT],
        ["-I", "DOCKER-USER", "-s", "172.16.0.0/12", "-j", "RETURN", "-m", "comment", "--comment", COMMENT],
        ["-A", "DOCKER-USER", "-p", "tcp", "-m", "multiport", "--dports", "80,443", "-j", "RETURN", "-m", "comment", "--comment", COMMENT],
        ["-A", "DOCKER-USER", "-j", "DROP", "-m", "comment", "--comment", COMMENT],
    ]
    applied: list[str] = []
    for spec in specs:
        _iptables(spec)
        applied.append(" ".join(spec))
    return applied


def apply_docker_user_rules_intel() -> list[str]:
    if os.geteuid() != 0:
        return ["skipped_not_root"]
    applied: list[str] = []
    if not _has_inneros_docker_user_rules():
        specs = [
            ["-I", "DOCKER-USER", "-m", "conntrack", "--ctstate", "RELATED,ESTABLISHED", "-j", "RETURN", "-m", "comment", "--comment", COMMENT],
            ["-I", "DOCKER-USER", "-i", "lo", "-j", "RETURN", "-m", "comment", "--comment", COMMENT],
            ["-I", "DOCKER-USER", "-s", LAN_CIDR, "-j", "RETURN", "-m", "comment", "--comment", COMMENT],
            ["-I", "DOCKER-USER", "-i", "tailscale0", "-j", "RETURN", "-m", "comment", "--comment", COMMENT],
            ["-A", "DOCKER-USER", "-j", "DROP", "-m", "comment", "--comment", COMMENT],
        ]
        for spec in specs:
            _iptables(spec)
            applied.append(" ".join(spec))
    return applied


def vultr_ufw_extend() -> str:
    run(["ufw", "default", "deny", "incoming"], check=False)
    run(["ufw", "default", "allow", "outgoing"], check=False)
    for port in ("22", "80", "443", "7661"):
        run(["ufw", "allow", f"{port}/tcp"], check=False)
    for port in VULTR_UFW_DENY_PORTS:
        run(["ufw", "deny", f"{port}/tcp"], check=False)
    run(["ufw", "deny", "27017/tcp"], check=False)
    run(["ufw", "--force", "enable"], check=False)
    st = run(["ufw", "status", "numbered"], check=False)
    return st.stdout or st.stderr or ""


def intel_ufw_lan_only() -> str:
    if os.geteuid() != 0:
        return "skipped_not_root"
    run(["ufw", "default", "deny", "incoming"], check=False)
    run(["ufw", "default", "allow", "outgoing"], check=False)
    run(["ufw", "allow", "from", LAN_CIDR], check=False)
    run(["ufw", "allow", "in", "on", "tailscale0"], check=False)
    run(["ufw", "allow", "22/tcp"], check=False)
    run(["ufw", "--force", "enable"], check=False)
    st = run(["ufw", "status", "numbered"], check=False)
    return st.stdout or st.stderr or ""


def main() -> int:
    target = (sys.argv[1] if len(sys.argv) > 1 else "vultr").lower()
    dry_run = os.getenv("DRY_RUN", "").lower() in {"1", "true", "yes"}
    report: dict[str, Any] = {"ok": True, "target": target, "dry_run": dry_run}

    if target == "vultr":
        report["ufw"] = vultr_ufw_extend()
        report["docker_user"] = apply_docker_user_rules_vultr()
        ss = run(["ss", "-lntp"], check=False)
        report["public_listeners"] = [
            ln
            for ln in (ss.stdout or "").splitlines()
            if "0.0.0.0:" in ln and ":22 " not in ln
        ]
    elif target == "intel":
        report["docker_rebinds"] = intel_docker_rebind(dry_run=dry_run)
        report["docker_user"] = apply_docker_user_rules_intel()
        report["ufw"] = intel_ufw_lan_only()
        errors = [x for x in report["docker_rebinds"] if x.get("error")]
        if errors:
            report["ok"] = False
            report["errors"] = errors
    elif target == "both":
        # caller runs twice on each host
        print(json.dumps({"ok": False, "error": "run_separately_per_host"}))
        return 1
    else:
        print(json.dumps({"ok": False, "error": "unknown_target"}))
        return 1

    print(json.dumps(report, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())