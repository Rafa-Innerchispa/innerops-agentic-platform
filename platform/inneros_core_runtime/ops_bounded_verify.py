"""Comandos de verificación acotados según la OPS — evita pytest genérico que falla."""
from __future__ import annotations

import re
from typing import Any


def _blob(task: dict[str, Any]) -> str:
    parts = [
        str(task.get("title") or ""),
        str(task.get("objective") or ""),
        str(task.get("correlation_id") or ""),
    ]
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    parts.append(str(payload.get("intent") or ""))
    return " ".join(parts).lower()


def resolve_bounded_verify_command(task: dict[str, Any], *, platform_python: str) -> list[str] | None:
    """None = no forzar verify (runner elige o no corre bounded)."""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("verify_command"):
        raw = payload["verify_command"]
        return list(raw) if isinstance(raw, list) else None
    text = _blob(task)
    if "github.repo" in text or "capability_gateway_github" in text or "regresión mcp" in text or "regresion mcp" in text:
        return [
            platform_python,
            "-m",
            "pytest",
            "-q",
            "--import-mode=importlib",
            "tests/test_capability_coordination_ops_create.py",
        ]
    if "aws_msp.lab_" in text or "aws msp" in text or "msp_lab" in text:
        return [
            platform_python,
            "-m",
            "pytest",
            "-q",
            "--import-mode=importlib",
            "tests/test_aws_msp_lab_plane.py",
        ]
    caps = payload.get("required_ids") or payload.get("mcp_capabilities")
    if isinstance(caps, list) and caps:
        safe = [re.sub(r"[^a-z0-9_.-]", "", str(c).lower()) for c in caps[:5]]
        if any("aws_msp" in c for c in safe):
            return [
                platform_python,
                "-m",
                "pytest",
                "-q",
                "--import-mode=importlib",
                "tests/test_aws_msp_lab_plane.py",
            ]
    if "canary" in text:
        return [
            platform_python,
            "-m",
            "unittest",
            "tests.test_provider_ops_canary_receipt",
        ]
    if str(task.get("task_class") or "").lower() == "verification":
        return [
            platform_python,
            "-m",
            "unittest",
            "tests.test_provider_ops_canary_receipt",
        ]
    return None