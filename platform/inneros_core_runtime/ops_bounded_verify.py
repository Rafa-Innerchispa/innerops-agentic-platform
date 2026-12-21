"""Comandos de verificación acotados según la OPS — evita pytest genérico que falla."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

PLATFORM_PINNED_TEST_MARKERS = (
    "tests/test_aws_msp_lab_plane.py",
    "tests/test_capability_coordination_ops_create.py",
    "tests.test_provider_ops_canary_receipt",
)


def platform_root() -> Path:
    env_root = Path(
        os.environ.get(
            "INNEROS_PLATFORM_ROOT",
            "/home/rlopez/innerops/inneros_core/platform",
        )
    ).expanduser()
    if (env_root / "inneros_core_runtime").is_dir():
        return env_root
    workspace_root = Path(__file__).resolve().parents[1]
    if (workspace_root / "inneros_core_runtime").is_dir():
        return workspace_root
    return env_root


def verify_uses_platform_tests(command: list[str] | None) -> bool:
    if not command:
        return False
    joined = " ".join(str(p) for p in command)
    return any(marker in joined for marker in PLATFORM_PINNED_TEST_MARKERS)


def platform_test_paths_missing_in_worktree(command: list[str], worktree: Path) -> bool:
    """True when verify targets platform-only tests absent from product worktree."""
    if not verify_uses_platform_tests(command):
        return False
    root = platform_root()
    for part in command:
        rel = str(part)
        if not rel.endswith(".py"):
            continue
        in_platform = (root / rel).is_file()
        in_wt = (worktree / rel).is_file() or (_repo_platform_dir(worktree) / rel).is_file()
        if in_platform and not in_wt:
            return True
    return False


def _repo_platform_dir(worktree: Path) -> Path:
    if (worktree / "platform" / "inneros_core_runtime").is_dir():
        return worktree / "platform"
    if (worktree / "inneros_core_runtime").is_dir():
        return worktree
    return worktree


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
    from inneros_core_runtime import ops_studio_render_routing as osr

    if osr.is_studio_render_task(task):
        return osr.studio_render_preflight_command()
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("verify_command"):
        raw = payload["verify_command"]
        return list(raw) if isinstance(raw, list) else None
    text = _blob(task)
    if "sin worktree ni pytest" in text or "orden de host" in text:
        return [
            platform_python,
            "-c",
            "from inneros_core_runtime.aws_msp_lab_plane import lab_transport_status; "
            "import json,sys; r=lab_transport_status(); sys.exit(0 if r.get('ok') else 2)",
        ]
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
    if "flashops" in text or "nexus buildathon" in text or "nexus router" in text:
        return [platform_python, "-m", "pytest", "-q", "flashops/tests"]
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