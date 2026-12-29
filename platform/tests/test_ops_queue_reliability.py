from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import ops_bounded_verify as obv
from inneros_core_runtime import ops_queue_reliability as oqr


def test_stale_claims_never_release_interactive_ide():
    now = datetime.now(timezone.utc)
    old = (now - timedelta(hours=2)).isoformat()
    past_lease = (now - timedelta(minutes=5)).isoformat()
    task = {
        "task_id": "ops_444b08483101",
        "status": "in_progress",
        "assignee": "cursor",
        "claimed_by": "cursor",
        "claim_token": "abc",
        "claimed_at": old,
        "lease_until": past_lease,
        "execution_lane": "cursor_interactive",
        "runner": "cursor_interactive",
        "do_not_auto_dispatch": True,
        "owner_authorized_at": old,
    }
    assert oqr.should_release_stale_claim(task, now=now) is False


def test_stale_claims_still_releases_headless_without_pid():
    now = datetime.now(timezone.utc)
    old = (now - timedelta(minutes=10)).isoformat()
    task = {
        "task_id": "ops_headless",
        "status": "in_progress",
        "assignee": "cursor",
        "claimed_at": old,
        "execution_lane": "local_dev_swarm",
        "do_not_auto_dispatch": False,
        "owner_authorized_at": old,
    }
    assert oqr.should_release_stale_claim(task, now=now) is True


def test_owner_push_auth_enables_dispatch():
    task = {
        "owner_authorized_at": "2026-12-02T00:00:00+00:00",
        "owner_authorization_channel": "inneros_push",
        "do_not_auto_dispatch": True,
    }
    assert oqr.owner_dispatch_eligible(task) is True


def test_github_capability_verify_not_msp():
    task = {
        "title": "P0 REGRESIÓN MCP github.repo.create",
        "objective": "restaurar capability_gateway_github",
    }
    cmd = obv.resolve_bounded_verify_command(task, platform_python="/usr/bin/python3")
    assert cmd
    assert "test_capability_coordination_ops_create" in " ".join(cmd)


def test_aws_msp_verify_plane_test():
    task = {"title": "AWS MSP", "payload": {"required_ids": ["aws_msp.lab_transport_status.v1"]}}
    cmd = obv.resolve_bounded_verify_command(task, platform_python="/usr/bin/python3")
    assert cmd
    assert "test_aws_msp_lab_plane" in " ".join(cmd)
    assert obv.verify_uses_platform_tests(cmd) is True


def test_device_fabric_verify_not_selected():
    task = {"title": "Bellini preflight solo lectura", "objective": "device fabric kantech"}
    assert obv.resolve_bounded_verify_command(task, platform_python="/usr/bin/python3") is None