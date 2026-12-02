from __future__ import annotations

import sys
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import coordination_ingest as ci


def test_aws_msp_correction_message_should_create_task():
    title = "CORRECCION: habilitar 3 capacidades AWS MSP en MCP"
    body = "x" * 500 + " Antigravity ENTREGUE capacidades MCP implementation worktree"
    payload = {
        "request_type": "MCP_capability_implementation_and_release_only",
        "required_ids": ["aws_msp.lab_transport_status.v1"],
    }
    assert ci.should_create_task(
        title=title,
        body=body,
        message_type="message",
        payload=payload,
        priority="high",
    )


def test_short_chat_not_forced_ops():
    assert not ci.should_create_task(
        title="Hola",
        body="solo una nota",
        message_type="message",
        payload={},
        priority="normal",
    )


def test_coordination_only_skips():
    assert not ci.should_create_task(
        title="CORRECCION: algo",
        body="orden" * 200,
        message_type="message",
        payload={"coordination_only": True, "required_ids": ["x"]},
        priority="high",
    )