#!/usr/bin/env python3
"""Instala Access One edge en InnerOs-Pi01 vía SSH (sin interacción)."""
from __future__ import annotations

import os
import sys
import time

import pexpect

PI = os.environ.get("PI_HOST", "192.168.1.97")
PI_USER = os.environ.get("PI_SSH_USER", "rlopez")
PI_PW = os.environ.get("PI_SSH_PASSWORD", "")
AMD = os.environ.get("AMD_HOST", "192.168.1.5")
AMD_USER = os.environ.get("AMD_SSH_USER", "rlopez")


def ssh_pw(host: str, user: str, password: str, cmd: str, timeout: int = 600) -> tuple[int, str]:
    spawn = pexpect.spawn(
        f"ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null {user}@{host} {cmd}",
        timeout=timeout,
        encoding="utf-8",
        codec_errors="replace",
    )
    try:
        idx = spawn.expect([r"[Pp]assword:", pexpect.EOF], timeout=30)
        if idx == 0:
            spawn.sendline(password)
            spawn.expect(pexpect.EOF, timeout=timeout)
    except pexpect.TIMEOUT:
        pass
    out = (spawn.before or "") + (spawn.after if isinstance(spawn.after, str) else "")
    return spawn.exitstatus if spawn.exitstatus is not None else 0, out


def scp_from_amd_to_pi(password: str) -> None:
    cmd = (
        f"scp -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
        f"{AMD_USER}@{AMD}:/tmp/access-one-edge-repo.tar.gz "
        f"{AMD_USER}@{AMD}:/tmp/bootstrap-pi01-offline.sh ~/"
    )
    print(f"scp from AMD to Pi ({PI})…")
    code, out = ssh_pw(PI, PI_USER, password, cmd, timeout=900)
    print(out[-2000:] if len(out) > 2000 else out)
    if code != 0:
        # scp may prompt twice (pi + amd)
        spawn = pexpect.spawn(
            f"ssh -o StrictHostKeyChecking=no {PI_USER}@{PI} "
            f"'scp -o StrictHostKeyChecking=no {AMD_USER}@{AMD}:/tmp/access-one-edge-repo.tar.gz ~/ && "
            f"scp -o StrictHostKeyChecking=no {AMD_USER}@{AMD}:/tmp/bootstrap-pi01-offline.sh ~/'",
            timeout=900,
            encoding="utf-8",
        )
        while True:
            try:
                idx = spawn.expect([r"[Pp]assword:", pexpect.EOF], timeout=120)
            except pexpect.TIMEOUT:
                break
            if idx == 0:
                spawn.sendline(password)
            else:
                break
        print(spawn.before or "")
    code, out = ssh_pw(
        PI,
        PI_USER,
        password,
        "test -f ~/access-one-edge-repo.tar.gz && ls -lh ~/access-one-edge-repo.tar.gz",
        timeout=60,
    )
    if "access-one-edge-repo.tar.gz" not in out:
        raise SystemExit("tarball missing on Pi after scp")


def install_on_pi(password: str) -> None:
    sudo = password.replace("'", "'\"'\"'")
    cmd = f"echo '{sudo}' | sudo -S bash ~/bootstrap-pi01-offline.sh ~/access-one-edge-repo.tar.gz"
    print("sudo install on Pi…")
    code, out = ssh_pw(PI, PI_USER, password, cmd, timeout=900)
    print(out[-4000:] if len(out) > 4000 else out)
    if code != 0 and "OK http://" not in out:
        raise SystemExit(f"Pi install failed exit={code}")
    code, out = ssh_pw(PI, PI_USER, password, "curl -fsS http://127.0.0.1:8788/api/health", timeout=30)
    print("health:", out.strip())


def main() -> None:
    password = PI_PW or (sys.argv[1] if len(sys.argv) > 1 else "")
    if not password:
        raise SystemExit("Set PI_SSH_PASSWORD or pass password arg")
    scp_from_amd_to_pi(password)
    install_on_pi(password)
    print("done", PI)


if __name__ == "__main__":
    main()