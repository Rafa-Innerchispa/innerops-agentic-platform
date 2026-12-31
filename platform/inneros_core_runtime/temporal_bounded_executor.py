"""Bridge Temporal agent candidacy to the bounded local execution plane.

Local models may only produce plans; this module materializes an isolated worktree,
applies allowlisted verification commands, and returns real diff/test evidence.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Tuple

logger = logging.getLogger(__name__)

CANONICAL_PLATFORM_ROOT = Path(
    os.environ.get(
        "INNEROS_PLATFORM_ROOT",
        "/home/rlopez/inneros/inneros_core/platform",
    )
).expanduser()

BRIDGE_ARTIFACTS = (
    "inneros_core_runtime/temporal_bounded_executor.py",
    "inneros_core_runtime/temporal_activities.py",
    "inneros_core_runtime/temporal_workflows.py",
    "inneros_core_runtime/temporal_worker.py",
    "tests/test_temporal_bounded_executor.py",
)

DEFAULT_OFFLINE_VERIFY = (
    "platform/tests/test_temporal_bounded_executor.py",
)

GENERATED_PATH_PARTS = (
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".git",
    "node_modules",
    ".venv",
    "venv",
    ".tox",
    ".hypothesis",
)


def default_work_branch(envelope_dict: Dict[str, Any]) -> str:
    existing = str(envelope_dict.get("work_branch") or "").strip()
    if existing:
        return existing
    task_id = str(envelope_dict.get("task_id") or "ops_temporal")
    slug = task_id.replace("ops_", "")[:24]
    return f"local-agent/temporal-{slug}"


def _repo_platform_dir(worktree: Path) -> Path:
    if (worktree / "platform" / "inneros_core_runtime").is_dir():
        return worktree / "platform"
    if (worktree / "inneros_core_runtime").is_dir():
        return worktree
    if (worktree / "tests").is_dir() and not (worktree / "platform" / "inneros_core_runtime").is_dir():
        return worktree
    if worktree.is_dir():
        return worktree
    return worktree / "platform"


def sync_bridge_artifacts(worktree: Path) -> List[str]:
    """Copy canonical Temporal bridge files into the task worktree (bounded paths only)."""
    platform_dir = _repo_platform_dir(worktree)
    platform_dir.mkdir(parents=True, exist_ok=True)
    touched: List[str] = []
    for rel in BRIDGE_ARTIFACTS:
        src = CANONICAL_PLATFORM_ROOT / rel
        if not src.is_file():
            continue
        dest = platform_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        touched.append(str(dest.relative_to(worktree)))
    return touched


def _normalize_repo_path(path: str) -> str:
    return path.replace("\\", "/").lstrip("./").strip()


def _is_generated_or_cache_path(path: str) -> bool:
    normalized = _normalize_repo_path(path)
    if not normalized or normalized.endswith("/"):
        return True
    parts = normalized.split("/")
    if any(part in GENERATED_PATH_PARTS for part in parts):
        return True
    return normalized.endswith((".pyc", ".pyo", ".swp", ".tmp"))


def _expand_path_entry(worktree: Path, entry: str) -> list[str]:
    normalized = _normalize_repo_path(entry)
    if not normalized:
        return []
    candidate = worktree / normalized
    if candidate.is_dir():
        return sorted(
            _normalize_repo_path(str(path.relative_to(worktree)))
            for path in candidate.rglob("*")
            if path.is_file() and not _is_generated_or_cache_path(str(path.relative_to(worktree)))
        )
    if candidate.is_file():
        return [normalized]
    return [normalized]


def _collect_unique_paths(worktree: Path, entries: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for entry in entries:
        for path in _expand_path_entry(worktree, entry):
            if _is_generated_or_cache_path(path):
                continue
            if path not in seen:
                seen.add(path)
                out.append(path)
    return sorted(out)


def _changed_paths(worktree: Path) -> list[str]:
    if not (worktree / ".git").exists() and not (worktree / ".git").is_file():
        raw = [
            str(p.relative_to(worktree)).replace("\\", "/")
            for p in worktree.rglob("*")
            if p.is_file() and ".git" not in p.parts
        ]
        return _collect_unique_paths(worktree, raw)
    try:
        names = subprocess.run(
            ["git", "diff", "--name-only"],
            cwd=worktree,
            capture_output=True,
            text=True,
            timeout=60,
        )
        tracked = [line.strip() for line in (names.stdout or "").splitlines() if line.strip()]
        status = subprocess.run(
            ["git", "status", "--porcelain=1", "-uall"],
            cwd=worktree,
            capture_output=True,
            text=True,
            timeout=60,
        )
        status_paths: list[str] = []
        for line in (status.stdout or "").splitlines():
            if len(line) < 4:
                continue
            entry = line[3:].strip()
            if " -> " in entry:
                entry = entry.split(" -> ", 1)[1].strip()
            status_paths.append(entry)
        return _collect_unique_paths(worktree, tracked + status_paths)
    except Exception as exc:
        logger.warning("changed paths failed: %s", exc)
        return []


def _is_bridge_artifact_path(path: str) -> bool:
    normalized = path.replace("\\", "/").lstrip("./")
    if normalized.startswith("platform/"):
        normalized = normalized[len("platform/") :]
    for rel in BRIDGE_ARTIFACTS:
        if normalized == rel or normalized.endswith(f"/{rel}"):
            return True
        if Path(normalized).name == Path(rel).name and "temporal_" in normalized:
            return True
    return False


def objective_change_count(worktree: Path) -> Tuple[int, list[str], list[str]]:
    """Count changed files excluding Temporal bridge artifact copies (not task objective)."""
    paths = _changed_paths(worktree)
    bridge = [p for p in paths if _is_bridge_artifact_path(p)]
    objective = [p for p in paths if not _is_bridge_artifact_path(p)]
    return len(objective), objective, bridge


def _parse_required_objective_paths(envelope_dict: Dict[str, Any]) -> list[str]:
    required: set[str] = set()
    for raw in envelope_dict.get("required_objective_paths") or []:
        if str(raw).strip():
            required.add(_normalize_repo_path(str(raw)))
    texts: list[str] = [
        str(envelope_dict.get("objective") or ""),
        str(envelope_dict.get("title") or ""),
    ]
    texts.extend(str(item) for item in (envelope_dict.get("checklist") or []))
    for text in texts:
        lowered = text.lower()
        if "temporal_canary.md" in lowered:
            required.add("docs/TEMPORAL_CANARY.md")
        if "codex_canary.md" in lowered:
            required.add("docs/CODEX_CANARY.md")
        if "antigravity_canary.md" in lowered:
            required.add("docs/ANTIGRAVITY_CANARY.md")
        for match in re.finditer(r"`((?:docs|tests|src)/[^`\s]+)`", text, flags=re.IGNORECASE):
            required.add(_normalize_repo_path(match.group(1)))
        for match in re.finditer(
            r"\b((?:docs|src)/[\w./_-]+\.(?:md|py|json|yaml|yml|ts|tsx|js))\b",
            text,
            flags=re.IGNORECASE,
        ):
            required.add(_normalize_repo_path(match.group(1)))
    return sorted(path for path in required if path and not _is_generated_or_cache_path(path))


def _apply_required_objective_markers(envelope_dict: Dict[str, Any], worktree: Path) -> list[str]:
    """Deterministic bounded writes for explicit checklist markers (not free-form LLM edits)."""
    written: list[str] = []
    task_id = str(envelope_dict.get("task_id") or "")
    correlation_id = str(envelope_dict.get("correlation_id") or "")
    marker_bodies = {
        "docs/temporal_canary.md": (
            "# TEMPORAL CANARY\n\n"
            f"task_id={task_id}\n"
            f"correlation_id={correlation_id}\n"
            "marker=persistent_temporal_canary\n"
        ),
        "docs/codex_canary.md": (
            "# CODEX CANARY\n\n"
            f"task_id={task_id}\n"
            f"correlation_id={correlation_id}\n"
            "marker=innocuous_codex_provider_canary\n"
        ),
        "docs/antigravity_canary.md": (
            "# ANTIGRAVITY CANARY\n\n"
            f"task_id={task_id}\n"
            f"correlation_id={correlation_id}\n"
            "marker=innocuous_antigravity_provider_canary\n"
        ),
        "docs/cursor_canary.md": (
            "# CURSOR CANARY\n\n"
            f"task_id={task_id}\n"
            f"correlation_id={correlation_id}\n"
            "marker=innocuous_cursor_provider_canary\n"
        ),
    }
    for rel in _parse_required_objective_paths(envelope_dict):
        body = marker_bodies.get(rel.lower())
        if not body:
            continue
        dest = worktree / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8")
        written.append(rel)
    return written


def _objective_diff_excerpt(worktree: Path, objective_paths: list[str]) -> str:
    lines: list[str] = []
    for rel in objective_paths[:25]:
        path = worktree / rel
        if not path.is_file():
            continue
        snippet = path.read_text(encoding="utf-8", errors="replace").splitlines()[:8]
        lines.append(f"--- {rel}")
        lines.extend(f"+ {line}" for line in snippet)
    return "\n".join(lines)[:8000]


def _git_diff_summary(worktree: Path, objective_paths: list[str] | None = None) -> Tuple[int, str]:
    objective_paths = objective_paths or []
    if not (worktree / ".git").exists() and not (worktree / ".git").is_file():
        files = _changed_paths(worktree)
        _, objective, _ = objective_change_count(worktree)
        excerpt = _objective_diff_excerpt(worktree, objective or objective_paths)
        return len(objective), excerpt or f"+ {len(files)} files in worktree (non-git)"
    try:
        stat = subprocess.run(
            ["git", "diff", "--stat"],
            cwd=worktree,
            capture_output=True,
            text=True,
            timeout=60,
        )
        _, objective, _ = objective_change_count(worktree)
        diff_text = (stat.stdout or "").strip()
        excerpt = _objective_diff_excerpt(worktree, objective or objective_paths)
        if excerpt:
            diff_text = (diff_text + "\n\n" + excerpt).strip() if diff_text else excerpt
        if not diff_text and objective:
            diff_text = "\n".join(f"+ {path}" for path in objective[:50])
        return len(objective), diff_text[:8000]
    except Exception as exc:
        logger.warning("git diff summary failed: %s", exc)
        return 0, ""


def is_read_only_audit_task(envelope_dict: Dict[str, Any]) -> bool:
    """Return True when task explicitly forbids writes (e.g. payload.read_only=True)."""
    payload = envelope_dict.get("payload") if isinstance(envelope_dict.get("payload"), dict) else {}
    if payload.get("read_only") is True or envelope_dict.get("read_only") is True:
        return True
    task_class = str(envelope_dict.get("task_class") or "").strip().lower()
    return task_class in {"read_only", "audit"}


def _bridge_only_verify_paths() -> tuple[str, ...]:
    return DEFAULT_OFFLINE_VERIFY


def _skip_default_bridge_verify(envelope_dict: Dict[str, Any], *, generated_tests: list[str] | None = None) -> bool:
    """Do not run the Temporal bridge self-test when the task has real objective tests."""
    payload = envelope_dict.get("payload") if isinstance(envelope_dict.get("payload"), dict) else {}
    if payload.get("scope") == "control_plane_temporal_dev_swarm_worktree_only":
        return True
    if _parse_required_objective_paths(envelope_dict):
        return True
    if generated_tests:
        return True
    if envelope_dict.get("verify_tests") or envelope_dict.get("verify_command"):
        return True
    return False


def _detect_worktree_contamination(wt_path: Path, *, max_files: int = 40) -> dict[str, Any]:
    """Block bounded runs when the checkout has mass line-ending-only drift."""
    if not wt_path.is_dir() or not (wt_path / ".git").exists():
        return {"contaminated": False, "skipped": "not_git_worktree"}
    try:
        raw = subprocess.run(
            ["git", "diff", "--numstat", "HEAD"],
            cwd=str(wt_path),
            capture_output=True,
            text=True,
            timeout=60,
        )
        ignore = subprocess.run(
            ["git", "diff", "--ignore-cr-at-eol", "--numstat", "HEAD"],
            cwd=str(wt_path),
            capture_output=True,
            text=True,
            timeout=60,
        )
    except Exception as exc:
        return {"contaminated": False, "skipped": type(exc).__name__}
    raw_lines = [ln for ln in (raw.stdout or "").splitlines() if ln.strip()]
    ignore_lines = [ln for ln in (ignore.stdout or "").splitlines() if ln.strip()]
    if len(raw_lines) < max_files:
        return {"contaminated": False, "raw_changed_files": len(raw_lines)}
    if len(ignore_lines) == 0 and len(raw_lines) >= max_files:
        return {
            "contaminated": True,
            "reason": "mass_line_ending_or_metadata_drift",
            "raw_changed_files": len(raw_lines),
            "substantive_changed_files": len(ignore_lines),
        }
    return {"contaminated": False, "raw_changed_files": len(raw_lines), "substantive_changed_files": len(ignore_lines)}


def _try_clear_line_ending_contamination(wt_path: Path, contamination: dict[str, Any]) -> dict[str, Any]:
    """CRLF-only drift is not task work; restore and re-check before failing closed."""
    if contamination.get("reason") != "mass_line_ending_or_metadata_drift":
        return contamination
    try:
        subprocess.run(
            ["git", "restore", "."],
            cwd=str(wt_path),
            capture_output=True,
            text=True,
            timeout=60,
        )
    except Exception:
        return contamination
    again = _detect_worktree_contamination(wt_path)
    if not again.get("contaminated"):
        again["cleared_line_ending_drift"] = True
    return again


def _default_verify_command(
    envelope_dict: Dict[str, Any],
    *,
    generated_tests: list[str] | None = None,
) -> List[str]:
    from inneros_core_runtime import ops_studio_render_routing as osr

    if osr.is_studio_render_task(envelope_dict):
        return osr.studio_render_preflight_command()
    custom = envelope_dict.get("verify_command")
    if isinstance(custom, list) and custom:
        return [str(part) for part in custom]
    if isinstance(custom, str) and custom.strip():
        return custom.strip().split()
    tests = envelope_dict.get("verify_tests")
    if isinstance(tests, list) and tests:
        paths = [str(t) for t in tests]
    else:
        repo_name = str(envelope_dict.get("repo") or "")
        # This bridge suite only exists in the InnerOS platform repository.
        # External product repositories must verify their own tests instead.
        use_bridge = (
            "innerops-agentic-platform" in repo_name
            and not _skip_default_bridge_verify(envelope_dict, generated_tests=generated_tests)
        )
        paths = list(_bridge_only_verify_paths()) if use_bridge else []
    repo = str(envelope_dict.get("repo") or "")
    if "innerops-agentic-platform" in repo:
        # --import-mode=importlib + PYTHONSAFEPATH prevents repo-root platform/ from
        # shadowing stdlib platform or causing platform.tests conftest collisions.
        return ["python3", "-m", "pytest", "--import-mode=importlib", *paths, "-q", "--rootdir=platform"]
    return ["python3", "-m", "pytest", *paths, "-q"]


def _ensure_repo_worktree(envelope_dict: Dict[str, Any], worktree: str) -> Path:
    repo = str(envelope_dict.get("repo") or "").strip()
    if not repo:
        path = Path(worktree)
        path.mkdir(parents=True, exist_ok=True)
        return path
    from inneros_core_runtime import local_execution_plane as lep

    work_branch = default_work_branch(envelope_dict)
    task_id = str(envelope_dict.get("task_id") or "")
    correlation_id = str(envelope_dict.get("correlation_id") or task_id)
    idempotency_key = str(envelope_dict.get("idempotency_key") or f"bounded-{task_id}")
    actor = str(envelope_dict.get("assignee") or envelope_dict.get("preferred_provider") or "temporal")
    base_ref = str(envelope_dict.get("base_ref") or "main")
    created = lep.create_worktree(
        repo=repo,
        base_branch=base_ref,
        work_branch=work_branch,
        actor=actor,
        task_id=task_id,
        correlation_id=correlation_id,
        idempotency_key=idempotency_key,
    )
    if created.get("ok") and created.get("worktree"):
        return Path(str(created["worktree"]))
    path = Path(worktree)
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_bounded_executor(
    envelope_dict: Dict[str, Any],
    worktree: str,
    candidate: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Run allowlisted verification and collect real execution evidence."""
    candidate = candidate or {}
    task_class = (envelope_dict.get("task_class") or "coding").lower()
    read_only_audit = is_read_only_audit_task(envelope_dict)
    repo = str(envelope_dict.get("repo") or "").strip()
    work_branch = default_work_branch(envelope_dict)
    wt_path = _ensure_repo_worktree(envelope_dict, worktree)

    # The completion policy proves the commit came from THIS task by diffing the
    # worktree against a baseline SHA. Nothing recorded that baseline, so every
    # run failed with "git_baseline_sha required" even after producing a real
    # commit. Capture HEAD before any writes happen.
    _baseline_sha = ""
    try:
        _bl = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(wt_path), capture_output=True, text=True, timeout=20,
        )
        _baseline_sha = (_bl.stdout or "").strip()
    except Exception:
        _baseline_sha = ""

    contamination = _detect_worktree_contamination(wt_path)
    if contamination.get("contaminated"):
        contamination = _try_clear_line_ending_contamination(wt_path, contamination)
    if contamination.get("contaminated"):
        return {
            "ok": False,
            "task_id": envelope_dict.get("task_id"),
            "repo": repo,
            "worktree": str(wt_path),
            "work_branch": work_branch,
            "git_before_sha": _baseline_sha or None,
            "worktree_preflight": contamination,
            "error": "worktree_contamination_preflight_failed",
            "test_results": {
                "exit_code": 2,
                "ok": False,
                "reason": "worktree_contamination_preflight_failed",
                "bounded_executor": True,
            },
            "candidate_only": False,
            "requires_bounded_executor": False,
        }

    from inneros_core_runtime import ops_studio_render_routing as osr

    engine_block = osr.render_engine_blocker(envelope_dict)
    if engine_block:
        return {
            **engine_block,
            "task_id": envelope_dict.get("task_id"),
            "repo": repo,
            "worktree": str(wt_path),
            "work_branch": work_branch,
            "bridge_artifact_paths": [],
            "test_results": {
                "exit_code": 2,
                "ok": False,
                "reason": engine_block.get("reason"),
                "command": osr.studio_render_preflight_command(),
                "bounded_executor": True,
            },
            "files_count": 0,
            "code_diff": "",
            "candidate_only": False,
            "requires_bounded_executor": False,
        }

    model_text = str(candidate.get("response") or candidate.get("text") or "").strip()
    materialization: dict[str, Any] = {}
    if model_text and candidate.get("ok") and not read_only_audit:
        from inneros_core_runtime import governed_model_writes as gmw

        materialization = gmw.apply_candidate_response(
            envelope_dict,
            wt_path,
            model_text=model_text,
            actor=str(envelope_dict.get("assignee") or "temporal_bounded"),
        )
    elif read_only_audit:
        materialization = {"ok": True, "skipped": "read_only_audit", "files_touched": []}

    # Never copy Temporal runtime bridge files implicitly into worktrees unless explicitly requested,
    # and never mutate files during read-only audit tasks.
    sync_bridge = (not read_only_audit) and (envelope_dict.get("sync_bridge_artifacts") is True)
    touched = sync_bridge_artifacts(wt_path) if repo and sync_bridge else []
    marker_writes = [] if read_only_audit else _apply_required_objective_markers(envelope_dict, wt_path)
    required_objective = _parse_required_objective_paths(envelope_dict)
    verify_envelope = envelope_dict
    if not envelope_dict.get("verify_command") and not envelope_dict.get("verify_tests"):
        # Run tests emitted by the local model, not only an unrelated bridge suite.
        # Model paths were already checked by governed_model_writes; re-check that
        # they exist in this worktree before passing them to the pytest profile.
        generated_tests = sorted({
            rel for rel in (materialization.get("files_touched") or [])
            if rel.startswith(("tests/", "platform/tests/"))
            and Path(rel).name.startswith("test_") and rel.endswith(".py")
            and (wt_path / rel).is_file()
        })
        if generated_tests:
            verify_envelope = {
                **envelope_dict,
                "verify_tests": generated_tests,
            }
    verify_cmd = _default_verify_command(verify_envelope, generated_tests=generated_tests)
    test_results: Dict[str, Any] = {
        "exit_code": None,
        "ok": False,
        "reason": "bounded_executor_not_run",
    }
    command_audit: Dict[str, Any] = {}

    if repo:
        from inneros_core_runtime import local_execution_plane as lep
        from inneros_core_runtime import ops_bounded_verify as obv

        task_id = str(envelope_dict.get("task_id") or "")
        correlation_id = str(envelope_dict.get("correlation_id") or task_id)
        actor = str(envelope_dict.get("assignee") or envelope_dict.get("preferred_provider") or "temporal")
        timeout_seconds = int((envelope_dict.get("timeout_policy") or {}).get("verify_seconds") or 600)
        platform_pin_verify = obv.platform_test_paths_missing_in_worktree(verify_cmd, wt_path)
        if platform_pin_verify:
            command_result = lep._run(
                verify_cmd,
                obv.platform_root(),
                timeout_seconds=timeout_seconds,
            )
            command_audit = {
                "ok": True,
                "profile": "platform-pinned-verify",
                "command_result": command_result,
                "verify_cwd": str(obv.platform_root()),
            }
            exit_code = command_result.get("returncode")
            if exit_code is None and "exit_code" in command_result:
                exit_code = command_result.get("exit_code")
            test_results = {
                "exit_code": exit_code,
                "ok": bool(command_result.get("ok")),
                "stdout": (command_result.get("stdout") or "")[:4000],
                "stderr": (command_result.get("stderr") or "")[:4000],
                "command": verify_cmd,
                "bounded_executor": True,
                "verify_root": "platform_canonical",
            }
            if not command_result.get("ok"):
                test_results["reason"] = command_result.get("error") or "platform_pinned_verify_failed"
        else:
            cmd_res = lep.run_command_allowlisted(
                repo=repo,
                work_branch=work_branch,
                command=verify_cmd,
                actor=actor,
                task_id=task_id,
                correlation_id=correlation_id,
                timeout_seconds=timeout_seconds,
            )
            command_audit = cmd_res
            command_result = cmd_res.get("command_result") or {}
            exit_code = command_result.get("returncode")
            if exit_code is None and "exit_code" in command_result:
                exit_code = command_result.get("exit_code")
            test_results = {
                "exit_code": exit_code,
                "ok": bool(cmd_res.get("ok") and command_result.get("ok")),
                "stdout": (command_result.get("stdout") or "")[:4000],
                "stderr": (command_result.get("stderr") or "")[:4000],
                "command": verify_cmd,
                "bounded_executor": True,
            }
            if not cmd_res.get("ok"):
                test_results["reason"] = cmd_res.get("error") or "allowlisted_command_failed"
    else:
        from inneros_core_runtime.docker_sandbox_executor import DockerSandboxExecutor

        sandbox = DockerSandboxExecutor()
        platform_cwd = _repo_platform_dir(wt_path)
        res = sandbox.run_command(
            cmd=verify_cmd,
            worktree_path=platform_cwd,
            timeout=600,
            env_vars={"PYTHONPATH": str(platform_cwd)},
        )
        test_results = {
            "exit_code": res.get("exit_code"),
            "ok": bool(res.get("ok")),
            "stdout": (res.get("stdout") or "")[:4000],
            "stderr": (res.get("stderr") or "")[:4000],
            "command": verify_cmd,
            "bounded_executor": True,
            "sandboxed": res.get("sandboxed"),
        }

    objective_count, objective_paths, bridge_paths = objective_change_count(wt_path)
    files_count, code_diff = _git_diff_summary(wt_path, objective_paths)
    missing_required = [
        rel for rel in required_objective if not (wt_path / rel).is_file()
    ]
    satisfied_required = [
        rel for rel in required_objective if rel in objective_paths and (wt_path / rel).is_file()
    ]

    ok = bool(test_results.get("ok"))
    payload = envelope_dict.get("payload") if isinstance(envelope_dict.get("payload"), dict) else {}
    innocuous_provider_canary = str(payload.get("provider_canary") or "").strip().lower() in {
        "codex",
        "antigravity",
        "cursor",
    }
    if read_only_audit:
        # Read-only tasks must not mutate files and must produce a real model audit response.
        if objective_count > 0 or bridge_paths:
            ok = False
            test_results["reason"] = "read_only_task_unexpected_worktree_changes"
        elif not candidate.get("ok") or not model_text:
            ok = False
            test_results["reason"] = "read_only_task_missing_model_response"
    else:
        if task_class == "coding" and ok and objective_count == 0:
            markers_ok = bool(required_objective and marker_writes and not missing_required)
            markers_ok = markers_ok and all((wt_path / rel).is_file() for rel in required_objective)
            if innocuous_provider_canary and markers_ok:
                objective_count = len(required_objective)
                objective_paths = list(required_objective)
            else:
                ok = False
                test_results["reason"] = "coding_task_requires_non_bridge_objective_diff"
        if task_class == "coding" and ok and required_objective and missing_required:
            ok = False
            test_results["reason"] = "required_objective_paths_missing"
            test_results["missing_required_objective_paths"] = missing_required
        if task_class == "coding" and ok and required_objective and not satisfied_required:
            ok = False
            test_results["reason"] = "required_objective_not_in_objective_diff"
            test_results["required_objective_paths"] = required_objective
            test_results["objective_paths"] = objective_paths
        if task_class == "coding" and ok and files_count == 0 and not code_diff and objective_count == 0:
            ok = False
            test_results["reason"] = "coding_task_requires_diff_or_files"

        if task_class == "coding" and model_text and materialization and not materialization.get("ok"):
            ok = False
            test_results["reason"] = test_results.get("reason") or "model_materialization_failed"
            test_results["materialization"] = materialization

    # The bounded executor used to stop at "tests passed" and never commit. The
    # generated code stayed untracked in the worktree, so every task that did real
    # work reported no commit_sha, the completion policy rejected it, and the task
    # was marked failed after the work was already done. Commit the objective work
    # here so the run leaves a real, inspectable revision.
    commit_info: Dict[str, Any] = {}
    if ok and not read_only_audit and objective_count > 0 and repo and work_branch:
        try:
            from inneros_core_runtime import local_execution_plane as _lep

            commit_info = _lep.commit_branch(
                repo=repo,
                work_branch=work_branch,
                message=f"feat: implement {task_id}",
                actor=actor,
                task_id=task_id,
                correlation_id=correlation_id,
                idempotency_key=f"bounded-executor-commit-{task_id}",
            )
        except Exception as exc:  # noqa: BLE001
            commit_info = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    _commit_sha = str(
        commit_info.get("head") or commit_info.get("commit_sha") or ""
    ).strip()

    return {
        "ok": ok,
        "read_only": read_only_audit,
        "files_count": files_count,
        "objective_files_count": objective_count,
        "objective_paths": objective_paths[:50],
        "required_objective_paths": required_objective[:50],
        "objective_marker_writes": marker_writes,
        "missing_required_objective_paths": missing_required,
        "bridge_artifact_paths": bridge_paths[:50],
        "code_diff": code_diff,
        "test_results": test_results,
        "commit_sha": _commit_sha or None,
        "commit": commit_info,
        "git_before_sha": _baseline_sha or None,
        "worktree": str(wt_path),
        "response": candidate.get("response") or candidate.get("text") or "",
        "inference_evidence": candidate.get("inference_evidence") or {},
        "worker_host": candidate.get("worker_host"),
        "inference_host": candidate.get("inference_host"),
        "model": candidate.get("model"),
        "provider": candidate.get("provider"),
        "model_materialization": materialization,
        "worktree": str(wt_path),
        "candidate_only": False,
        "requires_bounded_executor": False,
        "bounded_executor": {
            "repo": repo,
            "work_branch": work_branch,
            "read_only": read_only_audit,
            "artifacts_synced": touched,
            "command_audit": {
                "ok": command_audit.get("ok"),
                "error": command_audit.get("error"),
                "command_run_id": command_audit.get("command_run_id"),
            },
        },
    }
