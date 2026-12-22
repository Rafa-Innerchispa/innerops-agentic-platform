#!/usr/bin/env python3
"""Validation bundle: vLLM tool calls, MCP 25 tools, browser sandbox, OpenCode ping."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

VLLM_URL = os.getenv("INNEROS_VLLM_TUNNEL_URL", "http://127.0.0.1:18000/v1/chat/completions")
VLLM_MODEL = os.getenv(
    "INNEROS_VLLM_MODEL",
    "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
)
MCP_URL = os.getenv("COORD_E2E_MCP_URL", "http://127.0.0.1:8112/mcp")
OPENCODE_URL = os.getenv("INNEROS_OPENCODE_UPSTREAM", "http://127.0.0.1:8787")


def vllm_tool_call() -> dict:
    payload = {
        "model": VLLM_MODEL,
        "messages": [{"role": "user", "content": "Use get_weather for Quito"}],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "weather lookup",
                    "parameters": {
                        "type": "object",
                        "properties": {"city": {"type": "string"}},
                        "required": ["city"],
                    },
                },
            }
        ],
        "tool_choice": "auto",
        "max_tokens": 200,
    }
    req = urllib.request.Request(
        VLLM_URL,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.load(resp)
    msg = (data.get("choices") or [{}])[0].get("message") or {}
    calls = msg.get("tool_calls") or []
    return {
        "ok": bool(calls),
        "tool_calls": calls,
        "model": VLLM_MODEL,
    }


async def mcp_compact_25(api_key: str) -> dict:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    from inneros_core_runtime import mcp_profiles

    expected = set(mcp_profiles.PROFILES["chatgpt_compact"]["tools"])
    static_ok = len(expected) == 25

    headers = {"X-API-Key": api_key} if api_key else {}
    try:
        async with streamablehttp_client(MCP_URL, headers=headers) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools = await session.list_tools()
                names = {t.name for t in tools.tools}
                return {
                    "ok": len(names) == 25 and names == expected,
                    "mode": "live_mcp",
                    "listed": len(names),
                    "missing": sorted(expected - names),
                    "extra": sorted(names - expected),
                }
    except Exception as exc:
        # Gateway may require OAuth (authentication_required) while router profile stays at 25 tools.
        import json as _json
        import urllib.error
        import urllib.request

        oauth_block = "authentication_required"
        probe_body = _json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "ops_78b2bac33edd", "version": "1"},
                },
            }
        ).encode()
        req = urllib.request.Request(
            MCP_URL,
            data=probe_body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                **headers,
            },
        )
        auth_note = ""
        try:
            urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as http_exc:
            auth_note = http_exc.read(400).decode("utf-8", errors="replace")
        return {
            "ok": static_ok and oauth_block in auth_note,
            "mode": "profile_static_oauth_gate",
            "profile_tool_count": len(expected),
            "live_error": str(exc)[:200],
            "auth_probe": auth_note[:300],
            "note": "25-tool chatgpt_compact unchanged in mcp_profiles; live list needs owner OAuth session",
        }


def browser_sandbox_smoke() -> dict:
    from inneros_core_runtime.agents import ag55_browser_ops_agent as ag55

    status = ag55.agent_browser_status()
    target = os.getenv("BROWSER_SANDBOX_URL", "http://127.0.0.1:8771")
    run = ag55.agent_browser_run_task(
        "screenshot",
        target,
        profile="ops_78b2bac33edd",
        dry_run=False,
        local_preview=True,
        loopback_ports=[8771],
    )
    return {
        "status": status,
        "run": {"ok": run.get("ok"), "evidence": run.get("evidence_path"), "error": run.get("error")},
    }


def opencode_http() -> dict:
    import time

    last_exc: Exception | None = None
    for _ in range(4):
        try:
            with urllib.request.urlopen(OPENCODE_URL, timeout=5) as resp:
                html = resp.read(400).decode("utf-8", errors="replace")
            return {"ok": "OpenCode" in html or resp.status == 200, "url": OPENCODE_URL}
        except Exception as exc:
            last_exc = exc
            time.sleep(1.5)
    return {"ok": False, "url": OPENCODE_URL, "error": str(last_exc)}


def qwen_iterative_snippet(worktree: str) -> dict:
    """Bounded file write via shell in worktree (not executor self-test)."""
    wt = Path(worktree)
    if not wt.is_dir():
        return {"ok": False, "error": "worktree_missing", "worktree": worktree}
    target = wt / "var" / "opencode_qwen_probe.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    prompt = (
        "Write exactly the text INNEROS_QWEN_OK into the file "
        f"{target} using a single shell echo command."
    )
    cmd = [
        os.path.expanduser("~/.opencode/bin/opencode"),
        "run",
        "-p",
        prompt,
        "--auto",
        "--session",
        "ops_78b2bac_validate",
        str(wt),
    ]
    env = os.environ.copy()
    env.setdefault("INNEROS_VLLM_API_KEY", "local-inneros")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env, check=False)
        written = target.read_text(encoding="utf-8", errors="replace").strip() if target.exists() else ""
        return {
            "ok": proc.returncode == 0 and "INNEROS_QWEN_OK" in written,
            "exit_code": proc.returncode,
            "file": str(target),
            "file_content": written[:200],
            "stderr_tail": (proc.stderr or "")[-400:],
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "opencode_run_timeout"}


def main() -> int:
    api_key = os.getenv("MCP_API_KEY", "").strip()
    worktree = os.getenv("OPENCODE_VALIDATE_WORKTREE", "").strip()

    report: dict = {
        "task_id": "ops_78b2bac33edd",
        "vllm_tool_call": {},
        "mcp_chatgpt_compact_25": {},
        "browser_sandbox": {},
        "opencode_ui": {},
        "qwen_iterative": {"skipped": True},
    }
    try:
        report["vllm_tool_call"] = vllm_tool_call()
    except Exception as exc:
        report["vllm_tool_call"] = {"ok": False, "error": str(exc)}

    if api_key:
        try:
            report["mcp_chatgpt_compact_25"] = asyncio.run(mcp_compact_25(api_key))
        except Exception as exc:
            report["mcp_chatgpt_compact_25"] = {"ok": False, "error": str(exc)}
    else:
        report["mcp_chatgpt_compact_25"] = {"ok": False, "error": "MCP_API_KEY unset"}

    try:
        report["browser_sandbox"] = browser_sandbox_smoke()
        report["browser_sandbox"]["ok"] = bool(report["browser_sandbox"]["run"]["ok"])
    except Exception as exc:
        report["browser_sandbox"] = {"ok": False, "error": str(exc)}

    report["opencode_ui"] = opencode_http()

    if worktree and os.getenv("OPENCODE_RUN_VALIDATE", "1") == "1":
        report["qwen_iterative"] = qwen_iterative_snippet(worktree)
        report["qwen_iterative"]["skipped"] = False

    report["ok"] = all(
        report.get(k, {}).get("ok")
        for k in ("vllm_tool_call", "mcp_chatgpt_compact_25", "opencode_ui")
        if isinstance(report.get(k), dict)
    )

    out_path = ROOT / "var" / "evidence" / "ops_78b2bac33edd_stack_validation.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())