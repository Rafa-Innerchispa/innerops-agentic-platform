#!/usr/bin/env python3
"""Small CLI bridge so OpenCode/Qwen can invoke existing AG-55 browser tasks via shell."""
from __future__ import annotations
import argparse, json, os, sys

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("task", choices=["navigate", "screenshot", "fill_form", "click", "extract", "status"])
    ap.add_argument("--url", default="")
    ap.add_argument("--profile", default="")
    ap.add_argument("--values", default="{}")
    ap.add_argument("--selectors", default="{}")
    ap.add_argument("--extract-selector", default="")
    ap.add_argument("--click-selector", default="")
    ap.add_argument("--local-preview", action="store_true")
    ap.add_argument("--loopback-port", type=int, action="append", default=[])
    ap.add_argument("--timeout-ms", type=int, default=30000)
    a = ap.parse_args()
    from inneros_core_runtime.agents import ag55_browser_ops_agent as ag55
    try:
        values = json.loads(a.values); selectors = json.loads(a.selectors)
        if not isinstance(values, dict) or not isinstance(selectors, dict): raise ValueError("objects required")
    except Exception as exc:
        print(json.dumps({"ok": False, "error": "invalid_json_arguments", "detail": str(exc)})); return 2
    res = ag55.agent_browser_run_task(a.task, a.url, selectors=selectors, values=values, click_selector=a.click_selector, extract_selector=a.extract_selector, profile=a.profile, dry_run=False, timeout_ms=a.timeout_ms, local_preview=a.local_preview, loopback_ports=a.loopback_port or None)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1

if __name__ == "__main__":
    raise SystemExit(main())
