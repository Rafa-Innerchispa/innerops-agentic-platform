"""Tests for Qwen-first + bounded OpenAI Responses API escalation provider."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_core_runtime.openai_responses_provider import (
    HARD_MAX_OUTPUT_TOKENS,
    MissingOpenAIKeyError,
    assist_dev,
    call_openai_responses,
)


def test_missing_openai_key_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(
        "inneros_core_runtime.openai_responses_provider.resolve_openai_api_key",
        lambda: "",
    )
    with pytest.raises(MissingOpenAIKeyError):
        call_openai_responses("print hello")


def test_openai_responses_caps_output_tokens_and_logs_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-redacted-only")
    seen: dict = {}

    def fake_transport(req, timeout: int) -> dict:
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        seen["body"] = json.loads(req.data.decode("utf-8"))
        return {
            "id": "resp_test_123",
            "model": "gpt-4.1-mini",
            "output_text": "def add(a: int, b: int) -> int:\n    return a + b",
            "usage": {"input_tokens": 18, "output_tokens": 15, "total_tokens": 33},
        }

    log_file = tmp_path / "usage.jsonl"
    res = assist_dev(
        "Write add(a, b) in Python",
        project="living-lab",
        escalate=True,
        max_output_tokens=99999,
        transport=fake_transport,
        usage_log_path=log_file,
    )
    assert res["ok"] is True
    assert res["provider"] == "openai_responses_api"
    assert res["response_id"] == "resp_test_123"
    assert seen["url"] == "https://api.openai.com/v1/responses"
    assert seen["body"]["max_output_tokens"] == HARD_MAX_OUTPUT_TOKENS
    assert seen["body"]["store"] is False

    logged = json.loads(log_file.read_text(encoding="utf-8").strip())
    assert logged["project"] == "living-lab"
    assert logged["usage"]["total_tokens"] == 33


def test_qwen_first_skips_openai_when_escalate_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "inneros_core_runtime.openai_responses_provider.call_qwen_local",
        lambda prompt, max_tokens=256: {
            "ok": True,
            "provider": "qwen_amd_local",
            "model": "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
            "text": "ok",
            "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
            "latency_ms": 42.0,
            "external_spend_usd": 0.0,
        },
    )
    log_file = tmp_path / "usage.jsonl"
    res = assist_dev("ping", project="living-lab", escalate=False, usage_log_path=log_file)
    assert res["provider"] == "qwen_amd_local"
    assert res["external_spend_usd"] == 0.0
