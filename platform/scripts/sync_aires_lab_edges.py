#!/usr/bin/env python3
"""Provision Aires tenant + cámaras LAN en AMD y Pi (mismo inventario)."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile

import pexpect

VULTR = os.environ.get("VULTR_SSH", "root@45.32.171.62")
AMD_REPO = os.environ.get(
    "AMD_ACCESS_ONE_REPO",
    "/home/rlopez/inneros/inneros_core/workspaces/inneros-buildings-access-one",
)
PI = os.environ.get("PI_HOST", "192.168.1.97")
PI_USER = os.environ.get("PI_SSH_USER", "rlopez")
PI_PW = os.environ.get("PI_SSH_PASSWORD", "")


def vultr_camera_password() -> str:
    raw = subprocess.check_output(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            VULTR,
            "grep -E '^ACCESS_ONE_ID_CAMERA_PASSWORD' /etc/access-one/runtime.env | head -3",
        ],
        text=True,
    )
    for line in raw.splitlines():
        if "=" not in line or line.strip().startswith("#"):
            continue
        _, _, val = line.partition("=")
        if val.strip():
            return val.strip().strip('"').strip("'")
    raise SystemExit("camera_password_not_found_on_vultr")


def run_amd(cam_pw: str, repo: str) -> None:
    quoted = cam_pw.replace("'", "'\"'\"'")
    venv = f"{repo}/.venv/bin/python"
    db = f"{repo}/var/access_one.db"
    cmd = (
        f"cd {repo} && ACCESS_ONE_AIRES_CAMERA_PASSWORD='{quoted}' "
        f"{venv} scripts/provision_aires_del_batan_tenant.py --db {db} --apply && "
        f"ACCESS_ONE_AIRES_CAMERA_PASSWORD='{quoted}' "
        f"{venv} scripts/provision_aires_garita_guard.py --db {db} --apply"
    )
    out = subprocess.check_output(
        ["ssh", "-o", "BatchMode=yes", "rlopez@192.168.1.5", cmd],
        text=True,
        stderr=subprocess.STDOUT,
    )
    print("AMD provision OK")
    print(out[-1500:])


def run_pi(ssh_pw: str, cam_pw: str) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".envfrag", delete=False) as f:
        f.write(
            "ACCESS_ONE_ID_CAMERA_SNAPSHOT_URL__AIRES_DEL_BATAN_LAB="
            "http://192.168.1.186/ISAPI/Streaming/channels/101/picture\n"
        )
        f.write("ACCESS_ONE_ID_CAMERA_USER__AIRES_DEL_BATAN_LAB=admin\n")
        f.write(f"ACCESS_ONE_ID_CAMERA_PASSWORD__AIRES_DEL_BATAN_LAB={cam_pw}\n")
        f.write("ACCESS_ONE_ID_CAMERA_PREFER_GATEWAY=false\n")
        frag = f.name
    child = pexpect.spawn(
        f"scp -o StrictHostKeyChecking=no {frag} {PI_USER}@{PI}:/tmp/access-one-camera.envfrag",
        timeout=120,
        encoding="utf-8",
    )
    child.expect("password:")
    child.sendline(ssh_pw)
    child.expect(pexpect.EOF)
    os.unlink(frag)
    quoted_cam = cam_pw.replace("'", "'\"'\"'")
    sudo = ssh_pw.replace("'", "'\"'\"'")
    bash = (
        f"echo '{sudo}' | sudo -S bash -ec '"
        f"cat /tmp/access-one-camera.envfrag >> /etc/access-one/environment; "
        f"systemctl restart inneros-access-one-edge.service; sleep 5; "
        f"curl -fsS http://127.0.0.1:8788/api/health; "
        f"sudo -u accessone env ACCESS_ONE_DB=/var/lib/access-one/access_one.db "
        f"ACCESS_ONE_AIRES_CAMERA_PASSWORD=\"{quoted_cam}\" "
        f"/opt/access-one-edge/venv/bin/python /opt/access-one-edge/repo/scripts/provision_aires_del_batan_tenant.py --db /var/lib/access-one/access_one.db --apply; "
        f"sudo -u accessone env ACCESS_ONE_AIRES_CAMERA_PASSWORD=\"{quoted_cam}\" "
        f"/opt/access-one-edge/venv/bin/python /opt/access-one-edge/repo/scripts/provision_aires_garita_guard.py --db /var/lib/access-one/access_one.db --apply'"
    )
    c2 = pexpect.spawn(f"ssh -o StrictHostKeyChecking=no {PI_USER}@{PI} {bash}", timeout=300, encoding="utf-8")
    c2.expect("password:")
    c2.sendline(ssh_pw)
    c2.expect(pexpect.EOF, timeout=300)
    print("Pi provision:")
    print((c2.before or "")[-2500:])


def main() -> None:
    pi_pw = PI_PW or (sys.argv[1] if len(sys.argv) > 1 else "")
    if not pi_pw:
        raise SystemExit("need PI_SSH_PASSWORD")
    cam = vultr_camera_password()
    run_amd(cam, AMD_REPO)
    run_pi(pi_pw, cam)
    print("all edges synced")


if __name__ == "__main__":
    main()