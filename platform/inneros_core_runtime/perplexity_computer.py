"""Perplexity Computer CLI adapter. Default is dry / no-spend."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

CLI_CANDIDATES = (
    os.getenv("INNEROS_PERPLEXITY_BIN", "").strip(),
    str(Path.home() / ".local/bin/perplexity"),
    "perplexity",
)


def spend_enabled() -> bool:
    return os.getenv("INNEROS_PERPLEXITY_SPEND", "0").strip().lower() in {"1", "true", "yes", "on"}


def perplexity_cli_path() -> str:
    for cand in CLI_CANDIDATES:
        if not cand:
            continue
        if os.path.sep in cand or cand.startswith("."):
            p = Path(cand)
            if p.is_file():
                return str(p)
        found = shutil.which(cand)
        if found:
            return found
    return ""


def perplexity_status() -> dict[str, Any]:
    path = perplexity_cli_path()
    if not path:
        return {"ok": False, "error": "perplexity_cli_missing", "spend_enabled": spend_enabled()}
    try:
        proc = subprocess.run(
            [path, "--version"],
            capture_output=True,
            text=True,
            timeout=12,
            check=False,
        )
        version = (proc.stdout or proc.stderr or "").strip()[:240]
        return {
            "ok": proc.returncode == 0,
            "cli": path,
            "version": version,
            "spend_enabled": spend_enabled(),
            "exit_code": proc.returncode,
        }
    except Exception as exc:
        return {
            "ok": False,
            "cli": path,
            "error": type(exc).__name__,
            "detail": str(exc)[:200],
            "spend_enabled": spend_enabled(),
        }


def perplexity_query(prompt: str, *, dry_run: bool = True) -> dict[str, Any]:
    """Refuse live queries unless INNEROS_PERPLEXITY_SPEND=1 and dry_run is False."""
    text = (prompt or "").strip()
    if not text:
        return {"ok": False, "error": "prompt_required"}
    st = perplexity_status()
    if not st.get("ok"):
        return st
    if dry_run or not spend_enabled():
        return {
            "ok": True,
            "dry_run": True,
            "spent": False,
            "cli": st.get("cli"),
            "prompt_chars": len(text),
            "reason": "spend_disabled" if not spend_enabled() else "dry_run",
        }
    return {
        "ok": False,
        "error": "live_query_not_enabled_in_this_adapter",
        "hint": "InnerOS keeps Perplexity read-only unless the owner sets INNEROS_PERPLEXITY_SPEND=1 and a later allowlist.",
        "spent": False,
    }
