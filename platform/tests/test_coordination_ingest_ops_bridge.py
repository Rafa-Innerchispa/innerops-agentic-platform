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

# --- Advisory prose must not become an executable order -------------------
# Regression: ChatGPT sent an audit message titled "Feedback de auditoría ...
# recomendaciones sin duplicar trabajo". It contained the word "habilitar"
# once, inside a recommendation. _OWNER_EXECUTION_MARKERS matched it and
# InnerOS created ops_5f0cbe376db0, an executable order awaiting Cursor,
# on the owner's behalf and without his authorization. Eight technical
# recommendations became one dispatchable task because of one verb.


def test_chatgpt_advisory_audit_does_not_become_an_order():
    title = "Feedback de auditoría sobre informe 15 dic — recomendaciones sin duplicar trabajo"
    body = (
        "Ocho recomendaciones técnicas, sin autorización de gastos adicionales "
        "y sin interrumpir su trabajo actual.\n"
        "- Habilitar el carril de modelos abiertos en el catálogo MCP.\n"
        "- Revisar worktrees huérfanos en el nodo AMD.\n"
    )
    assert not ci.should_create_task(
        title=title,
        body=body,
        message_type="message",
        payload={},
        priority="normal",
    )


def test_observation_vocabulary_blocks_task_creation():
    for word in ("recomendación", "observaciones", "sugiero", "valoración", "no autorizo"):
        assert not ci.should_create_task(
            title=f"Nota: {word}",
            body="habilitar " + "x" * 500,
            message_type="message",
            payload={},
            priority="high",
        ), word


def test_status_messages_are_never_orders():
    assert not ci.should_create_task(
        title="CORRECCION: habilitar capacidad",
        body="implementar y entregar worktree " * 30,
        message_type="status",
        payload={},
        priority="high",
    )


def test_explicit_opt_in_still_creates_a_task():
    """The escape hatch must keep working for deliberate dispatch."""
    assert ci.should_create_task(
        title="Feedback de auditoría",
        body="recomendaciones varias " * 30,
        message_type="status",
        payload={"auto_create_ops_task": True},
        priority="normal",
    )


def test_real_owner_order_still_creates_a_task():
    """Control: a genuine order must not be silenced by the advisory filter."""
    assert ci.should_create_task(
        title="[OPS] habilitar 3 capacidades AWS MSP",
        body="implementar y entregar en worktree, abrir PR y fusionar",
        message_type="message",
        payload={},
        priority="high",
    )
