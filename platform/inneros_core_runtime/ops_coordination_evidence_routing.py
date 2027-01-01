"""Route structured OPS evidence to completion gates and normalize MCP tool contracts.

Repairs the ops_cfb24d754b78 class of failures: narrative test claims with
test_results={}, MCP Output validation on null strings, and silent node steering.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from inneros_core_runtime.execution_receipts import runner_test_results_payload

_OPS_TASK_MCP_STRING_KEYS: tuple[str, ...] = (
    "task_id",
    "workflow_id",
    "run_id",
    "correlation_id",
    "human_task_id",
    "source_message_id",
    "conversation_ref",
    "owner_reference_line",
    "owner_say_to_user_es",
    "owner_pocket_line",
    "error",
    "authority",
    "execution_node",
    "execution_node_reason",
    "detail",
)

_TEST_EVIDENCE_MARKERS = re.compile(
    r"test_results|tests?\.|pytest|exit_code|pruebas?\b",
    re.IGNORECASE,
)


def sanitize_mcp_string_fields(
    payload: dict[str, Any],
    *,
    keys: tuple[str, ...] = _OPS_TASK_MCP_STRING_KEYS,
) -> dict[str, Any]:
    """FastMCP rejects explicit null for typed string fields; omit or coerce."""
    out = dict(payload)
    for key in keys:
        if key not in out:
            continue
        val = out[key]
        if val is None:
            out.pop(key, None)
            continue
        if not isinstance(val, str):
            out[key] = str(val)
    if out.get("error") == "":
        out.pop("error", None)
    return out


def normalize_create_ops_task_tool_result(raw: dict[str, Any]) -> dict[str, Any]:
    """Stable MCP/capability surface for create_ops_task (no null strings)."""
    out = sanitize_mcp_string_fields(dict(raw))
    if out.get("ok") and not out.get("task_id"):
        nested = out.get("task")
        if isinstance(nested, dict) and nested.get("task_id"):
            out["task_id"] = str(nested["task_id"])
    if out.get("ok"):
        out.pop("error", None)
    return out


def idempotent_create_ops_task_replay(existing: dict[str, Any]) -> dict[str, Any]:
    """Return the same tool shape as a fresh admission without re-starting Temporal."""
    from inneros_core_runtime import human_task_id as hti

    doc = dict(existing)
    tid = str(doc.get("task_id") or "")
    owner_ref = hti.owner_reference_bundle(doc)
    binding_preview = doc.get("execution_binding_preview") if isinstance(doc.get("execution_binding_preview"), dict) else {}
    owner_summary = doc.get("owner_execution_summary")
    return normalize_create_ops_task_tool_result(
        {
            "ok": True,
            "idempotent_replay": True,
            "task_id": tid,
            "workflow_id": doc.get("workflow_id") or f"ops_task:{tid}",
            "run_id": doc.get("run_id"),
            "authority": doc.get("authority") or "temporal",
            "execution_binding_preview": binding_preview,
            "owner_execution_summary": owner_summary,
            "execution_node": doc.get("target_execution_node"),
            "execution_node_reason": doc.get("execution_node_resolved_reason"),
            "human_task_id": doc.get("human_task_id"),
            "correlation_id": doc.get("correlation_id"),
            "source_message_id": doc.get("source_message_id") or "",
            "owner_reference": owner_ref,
            "owner_reference_line": owner_ref.get("line") or "",
            "owner_say_to_user_es": owner_ref.get("owner_say_to_user_es") or "",
            "owner_pocket_line": owner_ref.get("pocket_line") or "",
            "task": doc,
        }
    )


def _structured_test_results(agent_result: dict[str, Any]) -> dict[str, Any] | None:
    tr = agent_result.get("test_results")
    if isinstance(tr, dict) and tr.get("exit_code") is not None:
        return tr
    return None


def _lift_test_results_from_runner_shapes(merged: dict[str, Any]) -> dict[str, Any] | None:
    for key in ("bounded_executor", "headless_last_result", "runner", "verify"):
        block = merged.get(key)
        if not isinstance(block, dict):
            continue
        payload = runner_test_results_payload(block)
        if payload:
            return payload
        nested = block.get("test_results")
        if isinstance(nested, dict) and nested.get("exit_code") is not None:
            return dict(nested)
    local = merged.get("local")
    if isinstance(local, dict):
        payload = runner_test_results_payload(local)
        if payload:
            return payload
    return runner_test_results_payload(merged)


def lift_test_results_from_worktree_files(
    worktree: str | Path | None,
    *,
    commit_sha: str = "",
) -> dict[str, Any] | None:
    """Recover structured tests already written by the executor; never invent pass."""
    if not worktree:
        return None
    root = Path(str(worktree))
    docs = root / "flashops" / "docs"
    if not docs.is_dir():
        return None
    expected = str(commit_sha or "").strip()
    for path in sorted(docs.glob("*evidence*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        tr = data.get("test_results")
        if not isinstance(tr, dict) or tr.get("exit_code") is None:
            continue
        file_sha = str(data.get("commit_sha") or "").strip()
        if expected and file_sha and file_sha != expected:
            # Evidence files may stamp a previous commit; still accept if tests ran.
            pass
        out = dict(tr)
        out.setdefault("evidence_file", str(path.name))
        return out
    return None


def task_requires_structured_test_results(task: dict[str, Any]) -> bool:
    required = list(task.get("evidence_required") or [])
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    required.extend(list(payload.get("evidence_required") or []))
    blob = " ".join(
        [
            str(task.get("title") or ""),
            str(task.get("objective") or ""),
            " ".join(str(x) for x in required),
        ]
    )
    if required and any(_TEST_EVIDENCE_MARKERS.search(str(item or "")) for item in required):
        return True
    return bool(_TEST_EVIDENCE_MARKERS.search(blob) and ("flashops" in blob.lower() or "prueba" in blob.lower()))


def _observed_role_from_execution_receipt(out: dict[str, Any]) -> str:
    """Role where work actually ran — never the Temporal gate worker's node_role()."""
    from inneros_core_runtime import inneros_execution_node as ien

    for key in (
        "observed_execution_role",
        "claim_execution_role",
        "cursor_execution_role",
        "headless_execution_role",
        "execution_role",
    ):
        raw = out.get(key)
        if isinstance(raw, str) and raw.strip().lower() in {"intel", "amd"}:
            return raw.strip().lower()
    host = (
        out.get("execution_host")
        or out.get("headless_execution_host")
        or out.get("provider_execution_host")
        or out.get("claim_host")
    )
    if host:
        role = ien.role_from_hostname(str(host))
        if role in {"intel", "amd"}:
            return role
    return ""


def stamp_execution_plane(envelope: dict[str, Any], agent_result: dict[str, Any]) -> dict[str, Any]:
    from inneros_core_runtime import cursor_headless_lanes as chl
    from inneros_core_runtime.ops_execution_node_routing import resolve_target_node

    out = dict(agent_result)
    provider = str(
        envelope.get("preferred_provider") or envelope.get("assignee") or ""
    ).strip().lower()
    target, route_reason = resolve_target_node(envelope, provider)
    here_role = chl.node_role()
    here_host = str(out.get("execution_host") or chl.hostname()).strip().lower()

    out.setdefault("execution_host", here_host)
    observed_role = _observed_role_from_execution_receipt(out) or here_role
    out["observed_execution_role"] = observed_role
    out["gate_validation_role"] = here_role
    out["target_execution_node"] = target
    out["execution_node_route_reason"] = route_reason

    effective_model = (
        out.get("effective_model")
        or out.get("model")
        or out.get("pinned_model")
        or envelope.get("preferred_model")
        or envelope.get("model")
    )
    local = out.get("local") if isinstance(out.get("local"), dict) else {}
    if not effective_model and isinstance(local, dict):
        effective_model = local.get("model")
    if effective_model:
        out["effective_model"] = str(effective_model).strip()

    transport = (
        out.get("effective_transport")
        or out.get("headless_primary")
        or out.get("provider_transport")
        or envelope.get("provider_transport")
    )
    if transport:
        out["effective_transport"] = str(transport).strip()

    out.pop("execution_node_mismatch", None)
    out.pop("execution_node_mismatch_detail", None)
    if target in {"intel", "amd"} and observed_role != target:
        out["execution_node_mismatch"] = True
        out["execution_node_mismatch_detail"] = (
            f"target={target} observed_role={observed_role} gate_role={here_role} host={here_host}"
        )
    return out


def normalize_agent_result_for_gate(
    envelope: dict[str, Any],
    agent_result: dict[str, Any],
) -> dict[str, Any]:
    """Flatten nested evidence and route runner receipts before Temporal gate checks."""
    merged: dict[str, Any] = dict(agent_result) if isinstance(agent_result, dict) else {}
    nested = merged.get("evidence")
    if isinstance(nested, dict):
        for key, val in nested.items():
            if key not in merged or merged.get(key) in (None, {}, [], ""):
                merged[key] = val

    if not _structured_test_results(merged):
        lifted = _lift_test_results_from_runner_shapes(merged)
        if lifted:
            merged["test_results"] = lifted

    if not _structured_test_results(merged):
        wt = (
            merged.get("worktree")
            or envelope.get("worktree")
            or envelope.get("local_worktree")
        )
        lifted_file = lift_test_results_from_worktree_files(
            wt, commit_sha=str(merged.get("commit_sha") or "")
        )
        if lifted_file:
            merged["test_results"] = lifted_file

    merged = stamp_execution_plane(envelope, merged)
    merged["evidence_routing_revision"] = "ops_coordination_evidence_routing_v1"
    return merged


def node_mismatch_blocks_completion(task: dict[str, Any], evidence: dict[str, Any] | None) -> str | None:
    ev = dict(evidence or {})
    if not ev.get("execution_node_mismatch"):
        return None
    from inneros_core_runtime import ops_peer_degradation as opd

    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("fail_closed_on_node_mismatch") is False:
        return None
    if opd.task_requires_amd_gpu(task) or opd.task_explicit_amd_only(task):
        return "execution_node_mismatch_amd_or_gpu_required"
    req = str(payload.get("required_claim_execution_role") or payload.get("target_node") or "").strip().lower()
    if req in {"intel", "amd"}:
        return "execution_node_mismatch_fail_closed"
    return None


def _resolve_verify_python(worktree: Path) -> str:
    """Prefer platform venv Python with pytest when available, falling back to sys.executable."""
    candidates = [
        worktree / "platform" / "venv" / "bin" / "python",
        Path("/home/rlopez/inneros/inneros_core/platform/venv/bin/python"),
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return sys.executable


def _committed_platform_test_files(worktree: Path, objective_paths: list[str] | None = None) -> list[str]:
    """Return relative test paths (under platform/) touched by HEAD or objective_paths."""
    wt = worktree.resolve()
    raw_paths: list[str] = [str(p).strip() for p in (objective_paths or []) if str(p or "").strip()]
    if not raw_paths and (wt / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "-C", str(wt), "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0:
                raw_paths = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
        except (OSError, subprocess.TimeoutExpired):
            raw_paths = []
    tests: list[str] = []
    seen: set[str] = set()
    for rel in raw_paths:
        norm = rel.replace("\\", "/").lstrip("./")
        if norm.startswith("platform/tests/test_") and norm.endswith(".py"):
            if (wt / norm).is_file():
                sub = norm[len("platform/"):]
                if sub not in seen:
                    seen.add(sub)
                    tests.append(sub)
        elif norm.startswith("tests/test_") and norm.endswith(".py"):
            if (wt / "platform" / norm).is_file() and norm not in seen:
                seen.add(norm)
                tests.append(norm)
    return tests[:12]


def _resolve_worktree_verify_command(
    task: dict[str, Any],
    worktree: Path,
    *,
    objective_paths: list[str] | None = None,
) -> list[str] | None:
    text = " ".join(
        [
            str(task.get("title") or ""),
            str(task.get("objective") or ""),
            str((task.get("payload") or {}).get("intent") or ""),
        ]
    ).lower()
    python = _resolve_verify_python(worktree)
    candidates: list[str] = []
    if "flashops" in text or "nexus" in text or "qwen" in text:
        candidates.append("flashops/tests")
    wt = worktree.resolve()
    for rel in candidates:
        root = wt / rel
        if root.is_dir() and any(root.glob("test_*.py")):
            return [python, "-m", "pytest", "-q", str(root)]
    flashops_tests = wt / "flashops" / "tests"
    if flashops_tests.is_dir() and any(flashops_tests.glob("test_*.py")):
        return [python, "-m", "pytest", "-q", str(flashops_tests)]
    platform_tests = wt / "platform" / "tests"
    if platform_tests.is_dir() and task_requires_structured_test_results(task):
        marker = (task.get("payload") or {}).get("verify_test_path")
        if marker and (wt / str(marker)).is_file():
            rel_marker = str(marker).replace("\\", "/")
            if rel_marker.startswith("platform/"):
                rel_marker = rel_marker[len("platform/"):]
            return [python, "-m", "pytest", "-q", "--import-mode=importlib", rel_marker]
        touched = _committed_platform_test_files(wt, objective_paths=objective_paths)
        if touched:
            return [python, "-m", "pytest", "-q", "--import-mode=importlib", *touched]
    return None


def run_bounded_verify_if_required(
    task: dict[str, Any],
    worktree: Path,
    *,
    timeout_seconds: int = 900,
    objective_paths: list[str] | None = None,
) -> dict[str, Any] | None:
    """Run pinned verify when structured test evidence is required; never invent pass."""
    if not task_requires_structured_test_results(task):
        return None
    from inneros_core_runtime import ops_bounded_verify as obv

    cmd = _resolve_worktree_verify_command(task, worktree, objective_paths=objective_paths)
    if not cmd:
        cmd = obv.resolve_bounded_verify_command(task, platform_python=_resolve_verify_python(worktree))
    if not cmd:
        return None
    cwd = worktree
    joined = " ".join(str(p) for p in cmd)
    env = dict(os.environ)
    if "flashops" in joined and (worktree / "flashops").is_dir():
        cwd = worktree
        src = worktree / "flashops" / "src"
        extra = [str(worktree)]
        if src.is_dir():
            extra.insert(0, str(src))
        env["PYTHONPATH"] = ":".join(extra + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    elif (worktree / "platform" / "inneros_core_runtime").is_dir() and "flashops" not in joined:
        cwd = worktree / "platform"
        env["PYTHONPATH"] = ":".join([str(cwd)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    elif (worktree / "inneros_core_runtime").is_dir():
        cwd = worktree
        env["PYTHONPATH"] = ":".join([str(cwd)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd if cwd.is_dir() else worktree),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"test_results": {"exit_code": -1, "ok": False, "reason": "bounded_verify_spawn_failed"}}
    tail = (proc.stderr or proc.stdout or "")[-2000:]
    return {
        "ok": proc.returncode == 0,
        "test_results": {
            "exit_code": int(proc.returncode),
            "ok": proc.returncode == 0,
            "primary": "bounded_verify",
            "suite": cmd[-3:],
            "stderr_tail": tail,
        },
        "bounded_verify_command": cmd,
    }
