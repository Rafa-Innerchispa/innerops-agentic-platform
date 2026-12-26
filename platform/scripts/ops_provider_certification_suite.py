#!/usr/bin/env python3
"""Certify Cursor / Codex / Antigravity at the same bar: read-only batch + bounded synthetic + fleet Intel matrix (+ optional minimal LLM)."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_PROVIDERS = "cursor,codex,antigravity"
PYTHON = os.getenv("INNEROS_PLATFORM_PYTHON") or str(ROOT / "venv" / "bin" / "python3")


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _run_script(script: str, argv: list[str], *, env: dict[str, str] | None = None) -> dict[str, Any]:
    cmd = [PYTHON, str(ROOT / "scripts" / script), *argv]
    merged = {**os.environ, "PYTHONPATH": str(ROOT)}
    if env:
        merged.update(env)
    proc = subprocess.run(cmd, cwd=str(ROOT), env=merged, capture_output=True, text=True, timeout=3600, check=False)
    parsed: dict[str, Any] | None = None
    if proc.stdout.strip():
        try:
            parsed = json.loads(proc.stdout)
        except json.JSONDecodeError:
            parsed = {"stdout_tail": proc.stdout[-4000:]}
    return {
        "script": script,
        "argv": argv,
        "exit_code": proc.returncode,
        "ok": proc.returncode == 0,
        "report": parsed,
        "stderr_tail": (proc.stderr or "")[-2000:],
    }


def _git_head() -> str:
    sha_file = ROOT / ".runtime_git_sha"
    if sha_file.is_file():
        pinned = sha_file.read_text(encoding="utf-8").strip()
        if pinned:
            return pinned
    proc = subprocess.run(
        ["git", "-C", str(ROOT.parent), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def main() -> int:
    parser = argparse.ArgumentParser(description="Unified provider certification (Cursor parity).")
    parser.add_argument("--providers", default=DEFAULT_PROVIDERS)
    parser.add_argument("--readonly-count", type=int, default=10)
    parser.add_argument("--batch-id", default="")
    parser.add_argument("--skip-readonly", action="store_true")
    parser.add_argument("--skip-bounded", action="store_true")
    parser.add_argument("--skip-fleet", action="store_true")
    parser.add_argument("--with-llm", action="store_true", help="Run minimal paid canary (Codex/Antigravity only).")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    batch_id = args.batch_id.strip() or f"cert-{_stamp()}-{uuid.uuid4().hex[:6]}"
    providers = args.providers.strip()

    attestation: dict[str, Any] = {
        "schema": "inneros.provider_certification.v1",
        "batch_id": batch_id,
        "platform_git_sha": _git_head(),
        "host": os.uname().nodename if hasattr(os, "uname") else "windows",
        "providers": [p.strip() for p in providers.split(",") if p.strip()],
        "started_at": _utc(),
        "dry_run": args.dry_run,
        "phases": {},
        "ok": True,
    }

    env_common = {
        "NOTIFY_OPS_CREATE_AUTHORIZATION": "0",
        "NOTIFY_OPS_TASKS": "0",
        "NOTIFY_OPS_AUTH_HA": "0",
        "NOTIFY_OPS_INNEROS_LIFECYCLE": "0",
        "INNEROS_OPS_SYNTHETIC_CANARY_AUTH": "1",
        "INNEROS_CODEX_OPS_ALLOW_MODEL_EXEC": "0",
        "INNEROS_ANTIGRAVITY_OPS_ALLOW_MODEL_EXEC": "0",
    }

    if args.dry_run:
        attestation["phases"]["plan"] = {
            "readonly": not args.skip_readonly,
            "bounded": not args.skip_bounded,
            "fleet_intel": not args.skip_fleet,
            "minimal_llm": args.with_llm,
            "readonly_count": args.readonly_count,
        }
        attestation["finished_at"] = _utc()
        print(json.dumps(attestation, indent=2))
        return 0

    if not args.skip_readonly:
        row = _run_script(
            "ops_provider_readonly_canary_batch.py",
            [
                "--providers",
                providers,
                "--count",
                str(args.readonly_count),
                "--batch-id",
                f"{batch_id}-readonly",
            ],
            env=env_common,
        )
        attestation["phases"]["readonly_batch"] = row
        if not row.get("ok"):
            attestation["ok"] = False

    if not args.skip_bounded:
        corr = f"{batch_id}-bounded"
        row = _run_script(
            "ops_provider_bounded_canary.py",
            ["--providers", providers, "--mode", "inline", "--correlation-id", corr],
            env=env_common,
        )
        attestation["phases"]["bounded_inline"] = row
        if not row.get("ok"):
            attestation["ok"] = False

    if not args.skip_fleet:
        fleet_rows: list[dict[str, Any]] = []
        for prov in attestation["providers"]:
            if prov not in {"cursor", "codex", "antigravity"}:
                continue
            proc = subprocess.run(
                [
                    PYTHON,
                    str(ROOT / "scripts" / "inneros_fleet_canary_matrix.py"),
                    "--single",
                    "intel",
                    prov,
                ],
                cwd=str(ROOT),
                env={**os.environ, "PYTHONPATH": str(ROOT), **env_common},
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
            try:
                parsed = json.loads(proc.stdout) if proc.stdout.strip() else {}
            except json.JSONDecodeError:
                parsed = {"stderr": proc.stderr[-1500:]}
            fleet_rows.append(
                {
                    "provider": prov,
                    "exit_code": proc.returncode,
                    "ok": proc.returncode == 0 and bool(parsed.get("ok")),
                    "report": parsed,
                }
            )
            if not fleet_rows[-1]["ok"]:
                attestation["ok"] = False
        attestation["phases"]["fleet_intel_matrix"] = fleet_rows

    if args.with_llm:
        llm_env = {
            **env_common,
            "INNEROS_CODEX_OPS_ALLOW_MODEL_EXEC": "1",
            "INNEROS_ANTIGRAVITY_OPS_ALLOW_MODEL_EXEC": "1",
            "INNEROS_CODEX_OPS_MINIMAL_CONTEXT": "1",
        }
        llm_providers = ",".join(p for p in attestation["providers"] if p in {"codex", "antigravity"})
        if llm_providers:
            row = _run_script(
                "ops_minimal_paid_canary.py",
                ["--providers", llm_providers],
                env=llm_env,
            )
            attestation["phases"]["minimal_llm"] = row
            if not row.get("ok"):
                attestation["ok"] = False

    attestation["finished_at"] = _utc()
    attestation["certified"] = attestation["ok"]

    ev_dir = ROOT.parent / "var" / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    ev_path = ev_dir / f"ops_provider_certification_{batch_id}.json"
    ev_path.write_text(json.dumps(attestation, indent=2, default=str), encoding="utf-8")
    attestation["evidence_path"] = str(ev_path)

    doc_path = ROOT / "docs" / "OPS_PROVIDER_CERTIFICATION_LATEST.json"
    doc_path.write_text(json.dumps(attestation, indent=2, default=str), encoding="utf-8")
    attestation["attestation_doc"] = str(doc_path)

    print(json.dumps(attestation, indent=2, default=str))
    return 0 if attestation["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())