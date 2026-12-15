"""Inference lanes: local Qwen (vLLM) vs Fireworks Nexus Auto. Both measured."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

LOCAL_URL = os.environ.get("FLASHOPS_LOCAL_URL", "http://127.0.0.1:8000/v1/chat/completions")
LOCAL_MODEL = os.environ.get(
    "FLASHOPS_LOCAL_MODEL", "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ"
)
NEXUS_URL = os.environ.get(
    "FLASHOPS_NEXUS_URL", "https://api.fireworks.ai/inference/v1/chat/completions"
)
NEXUS_MODEL = os.environ.get("FLASHOPS_NEXUS_MODEL", "auto")


def _post(url: str, payload: dict, headers: dict[str, str], timeout: float) -> dict:
    body = json.dumps(payload).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def _extract(data: dict) -> str:
    msg = (data.get("choices") or [{}])[0].get("message") or {}
    return (msg.get("content") or msg.get("reasoning_content") or "").strip()


def lane_local(prompt: str, max_tokens: int = 400) -> dict:
    t0 = time.time()
    try:
        data = _post(
            LOCAL_URL,
            {
                "model": LOCAL_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": max_tokens,
                "temperature": 0,
            },
            {},
            timeout=180,
        )
        dt = time.time() - t0
        usage = data.get("usage") or {}
        out_tok = usage.get("completion_tokens", 0)
        return {
            "lane": "local_qwen",
            "ok": True,
            "latency_s": round(dt, 2),
            "model": LOCAL_MODEL,
            "tokens_out": out_tok,
            "tok_per_s": round(out_tok / dt, 1) if dt else 0,
            "text": _extract(data),
        }
    except Exception as exc:
        return {
            "lane": "local_qwen",
            "ok": False,
            "latency_s": round(time.time() - t0, 2),
            "model": LOCAL_MODEL,
            "error": str(exc)[:200],
            "text": "",
        }


def lane_nexus(prompt: str, max_tokens: int = 400) -> dict:
    key = os.environ.get("FIREWORKS_API_KEY", "").strip()
    if not key:
        return {
            "lane": "nexus_auto",
            "ok": False,
            "latency_s": 0.0,
            "model": NEXUS_MODEL,
            "error": "FIREWORKS_API_KEY not set on host",
            "text": "",
        }
    t0 = time.time()
    try:
        data = _post(
            NEXUS_URL,
            {
                "model": NEXUS_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": max_tokens,
                "temperature": 0,
            },
            {"Authorization": f"Bearer {key}"},
            timeout=180,
        )
        dt = time.time() - t0
        usage = data.get("usage") or {}
        out_tok = usage.get("completion_tokens", 0)
        return {
            "lane": "nexus_auto",
            "ok": True,
            "latency_s": round(dt, 2),
            "model": data.get("model") or NEXUS_MODEL,
            "tokens_out": out_tok,
            "tok_per_s": round(out_tok / dt, 1) if dt else 0,
            "cost_usd": round(float(usage.get("cost") or 0), 6),
            "text": _extract(data),
        }
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        return {
            "lane": "nexus_auto",
            "ok": False,
            "latency_s": round(time.time() - t0, 2),
            "model": NEXUS_MODEL,
            "error": f"HTTP {exc.code}: {detail}",
            "text": "",
        }
    except Exception as exc:
        return {
            "lane": "nexus_auto",
            "ok": False,
            "latency_s": round(time.time() - t0, 2),
            "model": NEXUS_MODEL,
            "error": str(exc)[:200],
            "text": "",
        }


def build_prompt(snapshot: dict) -> str:
    alerts = snapshot.get("alerts", [])
    metrics = snapshot.get("metrics", {})
    lines = [
        f"host={snapshot.get('host')} load1={metrics.get('load1')} cores={metrics.get('cores')} "
        f"cpu_pct={metrics.get('cpu_pct')} mem_pct={metrics.get('mem_pct')} "
        f"disk_pct={(metrics.get('disk') or {}).get('pct')} "
        f"auth_fail_15m={metrics.get('auth_failures_15m')}",
        "alerts:",
    ]
    for a in alerts:
        lines.append(f"- [{a['severity']}] {a['signal']}: {a['message']}")
    lines.append(
        "\nYou are an SRE correlator for a live host. Decide whether these signals are a real "
        "incident or routine noise. Return STRICT JSON only, no prose, with keys: "
        '{"title": string, "confidence": number 0-1, "root_cause": string, '
        '"proposed_action": string, "evidence": [string]}. '
        "If signals are benign, say so and set a low confidence."
    )
    return "\n".join(lines)
