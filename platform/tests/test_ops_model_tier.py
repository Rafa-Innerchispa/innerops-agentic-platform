from __future__ import annotations

from inneros_core_runtime import ops_dispatch_policy as odp
from inneros_core_runtime import ops_model_tier as omt


def test_tier_economy_codex() -> None:
    assert omt.resolve_tier_model("codex", "economy") == "gpt-4.1-mini"


def test_resolve_preferred_model_uses_tier() -> None:
    task = {"payload": {"model_tier": "frontier"}, "assignee": "codex"}
    assert odp.resolve_preferred_model(task, "codex") == "gpt-6.2-sol"


def test_explicit_preferred_model_wins_over_tier() -> None:
    task = {"preferred_model": "gpt-4.1-mini", "payload": {"model_tier": "frontier"}}
    assert odp.resolve_preferred_model(task, "codex") == "gpt-4.1-mini"