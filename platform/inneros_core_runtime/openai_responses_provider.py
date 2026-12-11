"""Qwen-first development assistant with authorized OpenAI Responses API escalation.

Reuses Owner Vault for a single corporate OpenAI API key, executes tools/files locally only,
enforces strict output-token bounds, and logs token/latency usage to Mongo + local JSONL.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
DEFAULT_QWEN_URL = "http://127.0.0.1:18000/v1/chat/completions"
DEFAULT_QWEN_MODEL = "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ"
DEFAULT_OPENAI_MODEL = "gpt-4.1-mini"
HARD_MAX_OUTPUT_TOKENS = 2048


class MissingOpenAIKeyError(RuntimeError):
    """Raised when OpenAI escalation is requested without a key in Owner Vault or env."""


def resolve_openai_api_key() -> str:
    """Resolve single corporate OpenAI API key from Owner Vault first, then env."""
    try:
        from inneros_core_runtime import owner_vault

        for cat, key in (("openai", "api_key"), ("model_api_provider", "openai_api_key")):
            try:
                cred = owner_vault.get_owner_credential(key, category=cat, reveal=True)
                val = (cred.get("value") or cred.get("secret") or "").strip()
                if val:
                    return val
            except Exception:
                continue
    except Exception:
        pass
    return os.environ.get("OPENAI_API_KEY", "").strip()


def _log_usage(record: dict[str, Any], log_path: Path | None = None) -> None:
    target = log_path or Path(
        os.environ.get(
            "INNEROS_OPENAI_USAGE_LOG",
            "/home/rlopez/inneros/inneros_core/var/openai_responses_usage.jsonl",
        )
    )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass

    try:
        from raphiia_openai import mongo_store
        from raphiia_openai.settings import COL_AI_ROUTING_LOG

        db = mongo_store.get_db()
        db[COL_AI_ROUTING_LOG].insert_one(dict(record))
    except Exception:
        pass


def call_qwen_local(
    prompt: str,
    *,
    system_prompt: str = "You are a concise, precise software engineer.",
    max_tokens: int = 256,
    qwen_url: str | None = None,
    model: str | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    url = (qwen_url or os.environ.get("INNEROS_QWEN_URL", DEFAULT_QWEN_URL)).strip()
    model_id = (model or os.environ.get("INNEROS_QWEN_MODEL", DEFAULT_QWEN_MODEL)).strip()
    capped = max(16, min(int(max_tokens), HARD_MAX_OUTPUT_TOKENS))
    payload = {
        "model": model_id,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "max_tokens": capped,
    }
    t0 = time.monotonic()
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
    text = data["choices"][0]["message"]["content"]
    usage = data.get("usage") or {}
    return {
        "ok": True,
        "provider": "qwen_amd_local",
        "model": model_id,
        "text": text,
        "usage": {
            "input_tokens": int(usage.get("prompt_tokens", 0)),
            "output_tokens": int(usage.get("completion_tokens", 0)),
            "total_tokens": int(usage.get("total_tokens", 0)),
        },
        "latency_ms": latency_ms,
        "external_spend_usd": 0.0,
    }


def _extract_responses_text(data: dict[str, Any]) -> str:
    if isinstance(data.get("output_text"), str) and data["output_text"]:
        return data["output_text"]
    parts: list[str] = []
    for item in data.get("output") or []:
        for content in item.get("content") or []:
            if content.get("type") in ("output_text", "text") and content.get("text"):
                parts.append(str(content["text"]))
    return "\n".join(parts)


def call_openai_responses(
    prompt: str,
    *,
    instructions: str = "You are a concise, precise software engineer. Output code only when asked.",
    max_output_tokens: int = 256,
    model: str | None = None,
    api_key: str | None = None,
    transport: Callable[[urllib.request.Request, int], dict[str, Any]] | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    key = (api_key or resolve_openai_api_key()).strip()
    if not key:
        raise MissingOpenAIKeyError(
            "OpenAI API key not found in Owner Vault (category='openai', key='api_key') or OPENAI_API_KEY env."
        )
    model_id = (model or os.environ.get("INNEROS_OPENAI_MODEL", DEFAULT_OPENAI_MODEL)).strip()
    capped = max(16, min(int(max_output_tokens), HARD_MAX_OUTPUT_TOKENS))
    payload = {
        "model": model_id,
        "instructions": instructions,
        "input": prompt,
        "max_output_tokens": capped,
        "store": False,
    }
    req = urllib.request.Request(
        OPENAI_RESPONSES_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    t0 = time.monotonic()
    if transport is not None:
        data = transport(req, timeout)
    else:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
    usage = data.get("usage") or {}
    return {
        "ok": True,
        "provider": "openai_responses_api",
        "response_id": data.get("id"),
        "model": data.get("model") or model_id,
        "text": _extract_responses_text(data),
        "usage": {
            "input_tokens": int(usage.get("input_tokens", 0)),
            "output_tokens": int(usage.get("output_tokens", 0)),
            "total_tokens": int(usage.get("total_tokens", 0)),
        },
        "latency_ms": latency_ms,
    }


def assist_dev(
    prompt: str,
    *,
    project: str = "living-lab",
    escalate: bool = False,
    allow_openai_fallback: bool = False,
    max_output_tokens: int = 256,
    openai_model: str | None = None,
    transport: Callable[[urllib.request.Request, int], dict[str, Any]] | None = None,
    usage_log_path: Path | None = None,
) -> dict[str, Any]:
    """Local-first Qwen AMD dev assistant with bounded OpenAI Responses API escalation."""
    if not escalate:
        try:
            res = call_qwen_local(prompt, max_tokens=max_output_tokens)
            _log_usage(
                {
                    "ts_utc": datetime.now(timezone.utc).isoformat(),
                    "project": project,
                    "provider": res["provider"],
                    "model": res["model"],
                    "usage": res["usage"],
                    "latency_ms": res["latency_ms"],
                    "escalated": False,
                },
                log_path=usage_log_path,
            )
            return res
        except Exception as exc:
            if not allow_openai_fallback:
                raise RuntimeError(f"Qwen local failed and OpenAI escalation not authorized: {exc}") from exc

    res = call_openai_responses(
        prompt,
        max_output_tokens=max_output_tokens,
        model=openai_model,
        transport=transport,
    )
    _log_usage(
        {
            "ts_utc": datetime.now(timezone.utc).isoformat(),
            "project": project,
            "provider": res["provider"],
            "response_id": res.get("response_id"),
            "model": res["model"],
            "usage": res["usage"],
            "latency_ms": res["latency_ms"],
            "escalated": True,
        },
        log_path=usage_log_path,
    )
    return res
