"""Regression: chatgpt_compact must never publish more than 25 MCP tools."""

from __future__ import annotations

import sys
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import mcp_profiles as mp


def test_chatgpt_compact_tool_count_and_validation():
    profile = mp.get_profile("chatgpt_compact")
    assert profile["ok"] is True
    tools = list(profile["tools"])
    assert len(tools) == 25
    assert profile["max_tools"] == 25
    assert len(tools) == profile["max_tools"]

    validation = mp.validate_profiles()
    assert validation["ok"] is True
    compact_errors = [
        e for e in validation.get("errors") or [] if e.get("profile") == "chatgpt_compact"
    ]
    assert compact_errors == []