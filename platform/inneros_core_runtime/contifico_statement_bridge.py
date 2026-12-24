"""Bridge to the existing local Banco del Pacifico OCR/reconciliation engine.

The OCR implementation lives in the existing QuoteOps workspace and already
uses PyMuPDF + RapidOCR locally (no external model credits).  This bridge keeps
that engine isolated while exposing it as an InnerOS capability with path
containment and candidate-only semantics: parsing never mutates Contifico.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

QUOTEOPS_ROOT = Path(os.getenv("INNEROS_QUOTEOPS_ROOT", "/home/rlopez/projects/ralphiia-quoteops"))
QUOTEOPS_PYTHON = Path(
    os.getenv("INNEROS_QUOTEOPS_PYTHON", str(QUOTEOPS_ROOT / ".venv/bin/python"))
)
STATEMENTS_DIR = Path(
    os.getenv(
        "INNEROS_PACIFICO_STATEMENTS_DIR",
        str(QUOTEOPS_ROOT / "data/estados_cuenta"),
    )
)
RUNNER = QUOTEOPS_ROOT / "scripts/run_reconciliation_pilot.py"


def _resolve_statement_path(statement_path: str) -> Path:
    base = STATEMENTS_DIR.resolve()
    raw = Path(str(statement_path or "").strip())
    candidate = raw if raw.is_absolute() else base / raw
    resolved = candidate.resolve()
    if resolved != base and base not in resolved.parents:
        raise ValueError("statement_path_outside_allowed_directory")
    if resolved.suffix.lower() != ".pdf":
        raise ValueError("statement_must_be_pdf")
    if not resolved.is_file():
        raise ValueError("statement_not_found")
    return resolved


def list_pacifico_statements(*, limit: int = 100) -> dict[str, Any]:
    """List candidate Banco del Pacifico statement PDFs without parsing them."""
    base = STATEMENTS_DIR.resolve()
    if not base.is_dir():
        return {"ok": False, "error": "statements_dir_not_found", "dir": str(base)}
    rows: list[dict[str, Any]] = []
    for path in sorted(base.glob("*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True):
        name = path.name
        if "pacifico" not in name.lower() and "pacífico" not in name.lower():
            continue
        rows.append(
            {
                "file": name,
                "path": str(path),
                "size_bytes": path.stat().st_size,
                "modified_at": path.stat().st_mtime,
            }
        )
        if len(rows) >= max(1, min(int(limit or 100), 500)):
            break
    return {"ok": True, "dir": str(base), "count": len(rows), "statements": rows}


def parse_pacifico_statement(
    statement_path: str,
    *,
    apply: bool = False,
    timeout_s: int = 300,
) -> dict[str, Any]:
    """Run the local OCR/candidate engine on one PDF.

    ``apply`` only persists staging documents/candidates in QuoteOps
    collections.  It never changes Contifico documents or payments.
    """
    try:
        resolved = _resolve_statement_path(statement_path)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not QUOTEOPS_PYTHON.is_file() or not RUNNER.is_file():
        return {"ok": False, "error": "quoteops_ocr_runtime_missing", "python": str(QUOTEOPS_PYTHON), "runner": str(RUNNER)}
    env = os.environ.copy()
    env["PYTHONPATH"] = str(QUOTEOPS_ROOT)
    cmd = [str(QUOTEOPS_PYTHON), str(RUNNER), str(resolved)]
    if apply:
        cmd.append("--apply")
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(QUOTEOPS_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=max(30, min(int(timeout_s or 300), 1800)),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "statement_parse_timeout", "file": resolved.name}
    stdout = (proc.stdout or "").strip()
    if proc.returncode != 0:
        return {
            "ok": False,
            "error": "statement_parse_failed",
            "returncode": proc.returncode,
            "stderr": (proc.stderr or "")[-1200:],
            "file": resolved.name,
        }
    try:
        parsed = json.loads(stdout.splitlines()[-1]) if stdout else {}
    except json.JSONDecodeError:
        return {"ok": False, "error": "statement_parser_invalid_json", "stdout_tail": stdout[-1200:], "file": resolved.name}
    return {
        **parsed,
        "file": resolved.name,
        "apply": bool(apply),
        "mutates_contifico": False,
        "requires_human_approval_for_matching": True,
    }
