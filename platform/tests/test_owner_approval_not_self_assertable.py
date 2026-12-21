"""The owner gate must not be satisfiable by the caller's own JSON.

Proven live on 2026-12-15: an agent claimed ops_5f0cbe376db0 with
owner_approved=True while owner_authorized_at was absent, and the claim
succeeded. Worse, the claim then wrote owner_authorized_at, so a single forged
claim became durable authorization that outlived the claim itself.

These tests pin both halves: approval must be trusted, and a claim must never
mint a grant.
"""

from __future__ import annotations

from inneros_core_runtime import interactive_ops_runner as ior


def test_agent_supplied_approval_is_not_trusted() -> None:
    assert (
        ior.owner_approval_is_trusted(
            owner_approved=True, owner_actor="CURSOR_SELF", channel=""
        )
        is False
    )
    assert (
        ior.owner_approval_is_trusted(
            owner_approved=True, owner_actor="CHATGPT", channel="mcp"
        )
        is False
    )


def test_verified_owner_channel_is_trusted() -> None:
    for channel in ("whatsapp", "telegram", "alexa", "owner_shell"):
        assert ior.owner_approval_is_trusted(
            owner_approved=True, owner_actor="OPS_AUTOPILOT", channel=channel
        ) is True, channel


def test_owner_record_actor_is_trusted_without_channel() -> None:
    assert (
        ior.owner_approval_is_trusted(
            owner_approved=True, owner_actor="RAFAEL", channel=""
        )
        is True
    )


def test_approval_flag_false_is_never_trusted() -> None:
    assert (
        ior.owner_approval_is_trusted(
            owner_approved=False, owner_actor="RAFAEL", channel="whatsapp"
        )
        is False
    )


def test_claim_does_not_mint_authorization() -> None:
    """A claim is not a grant; the update must not set owner_authorized_at."""
    import inspect

    from inneros_core_runtime import cursor_ops_runner as cor

    src = inspect.getsource(cor.claim_ops_task)
    assert "Never mint durable authorization" in src
    assert 'or now,' not in src.split("owner_authorized_at")[1][:60]
