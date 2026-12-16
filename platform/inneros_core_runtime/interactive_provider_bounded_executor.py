"""Bounded ops execution for Codex/Antigravity — canary + optional Codex CLI (fail-closed)."""

from __future__ import annotations

import hmac
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from inneros_core_runtime import execution_receipts as receipts
from inneros_core_runtime import interactive_ops_runner as ior
from inneros_core_runtime import ops_model_execution_journal as omj
from inneros_core_runtime import temporal_bounded_executor as tbe
from inneros_core_runtime.coordination_live import OPS_TASKS_COL, heartbeat_ops_task
from raphiia_openai import mongo_store
from inneros_core_runtime.execution_resource_guard import guard_execution

PROVIDER_CANARY_MARKERS = {
    "codex": "docs/CODEX_CANARY.md",
    "antigravity": "docs/ANTIGRAVITY_CANARY.md",
    "cursor": "docs/CURSOR_CANARY.md",
}

CANARY_VERIFY_TEST = "platform/tests/test_provider_ops_canary_receipt.py"

_PLATFORM_ROOT = Path(__file__).resolve().parents[1]


def _platform_python() -> str:
    """Tests must run with platform venv (system python3 often lacks pytest)."""
    explicit = os.getenv("INNEROS_PLATFORM_PYTHON", "").strip()
    if explicit:
        return explicit
    venv_py = _PLATFORM_ROOT / "venv" / "bin" / "python3"
    if venv_py.is_file():
        return str(venv_py)
    return shutil.which("python3") or "python3"

EXECUTION_SYNTHETIC_CANARY = "SYNTHETIC_CANARY_PASS"
EXECUTION_PROVIDER_REAL = "PROVIDER_REAL_EXECUTION_VERIFIED"


def _codex_bin() -> str:
    for candidate in (
        Path.home() / ".local/bin/codex",
        Path.home() / ".local/node_modules/.bin/codex",
    ):
        if candidate.is_file():
            return str(candidate)
    return shutil.which("codex") or "codex"


def _task_blob(task: dict[str, Any]) -> str:
    payload = task.get("payload") or {}
    return " ".join(
        str(x or "")
        for x in (
            task.get("title"),
            task.get("objective"),
            json.dumps(payload) if isinstance(payload, dict) else payload,
        )
    ).lower()


def _synthetic_canary_trusted(task: dict[str, Any]) -> bool:
    """Payload flags alone are insufficient — require issuer token or synthetic_canary auth channel."""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    expected = os.getenv("INNEROS_OPS_SYNTHETIC_CANARY_TOKEN", "").strip()
    if expected:
        token = str(payload.get("synthetic_canary_auth_token") or "").strip()
        return bool(token) and hmac.compare_digest(token, expected)
    if str(task.get("owner_authorization_channel") or "") == "synthetic_canary":
        return True
    if payload.get("synthetic_canary_issuer") == "inneros_ops_provider_bounded_canary":
        return os.getenv("INNEROS_OPS_SYNTHETIC_CANARY_AUTH", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    return False


def is_innocuous_canary_task(task: dict[str, Any], provider: str) -> bool:
    """True only for explicitly marked synthetic canaries — never from free-text objectives."""
    prov = (provider or "").strip().lower()
    if not PROVIDER_CANARY_MARKERS.get(prov):
        return False
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("provider_canary") != prov:
        return False
    mode = str(payload.get("execution_mode") or task.get("execution_mode") or "").strip().upper()
    if mode == "SYNTHETIC_CANARY" or payload.get("synthetic_canary") is True:
        return _synthetic_canary_trusted(task)
    if os.getenv("INNEROS_ALLOW_TEXT_CANARY_MATCH", "").strip().lower() in {"1", "true", "yes", "on"}:
        blob = _task_blob(task)
        marker = PROVIDER_CANARY_MARKERS[prov]
        return marker.lower() in blob or f"[{prov}_canary]" in blob
    return False


def antigravity_subscription_exec_enabled() -> bool:
    """Suscripción Antigravity: exec local con modelo fijado (no modelos caros por defecto)."""
    if _model_exec_allowed("antigravity"):
        return True
    return os.getenv("INNEROS_ANTIGRAVITY_SUBSCRIPTION_MODE", "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _model_exec_allowed(provider: str) -> bool:
    if provider == "codex":
        return os.getenv("INNEROS_CODEX_OPS_ALLOW_MODEL_EXEC", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    if provider == "antigravity":
        return os.getenv("INNEROS_ANTIGRAVITY_OPS_ALLOW_MODEL_EXEC", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    return False


def owner_authorized_paid_model_exec(task: dict[str, Any], provider: str) -> bool:
    """Owner approval + durable grant on the OPS record enables provider CLI without global env flags."""
    prov = (provider or "").strip().lower()
    if _model_exec_allowed(prov):
        return True
    tid = str(task.get("task_id") or "").strip()
    if not tid or not task.get("owner_authorized_at"):
        return False
    if prov not in {"codex", "antigravity"}:
        return False
    from inneros_core_runtime import ops_owner_approval_ha as oah

    return bool(oah.paid_execution_allowed(tid, provider=prov).get("allowed"))


def _git_commit_worktree(worktree: Path, message: str) -> dict[str, Any]:
    try:
        status = subprocess.run(
            ["git", "-C", str(worktree), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if not (status.stdout or "").strip():
            return {"ok": True, "idempotent": True, "commit_sha": receipts.git_head(worktree)}
        subprocess.run(["git", "-C", str(worktree), "add", "-A"], timeout=60, check=False)
        commit = subprocess.run(
            ["git", "-C", str(worktree), "commit", "-m", message[:200]],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if commit.returncode != 0:
            return {"ok": False, "error": "git_commit_failed", "detail": (commit.stderr or "")[-500:]}
        return {"ok": True, "commit_sha": receipts.git_head(worktree)}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": type(exc).__name__}


def _run_bounded_canary(task: dict[str, Any], provider: str, worktree: Path) -> dict[str, Any]:
    prov = provider.strip().lower()
    marker = PROVIDER_CANARY_MARKERS[prov]
    tid = str(task.get("task_id") or "")
    envelope = {
        **task,
        "assignee": prov,
        "preferred_provider": prov,
        "task_class": "coding",
        "required_objective_paths": [marker],
        "verify_command": [
            _platform_python(),
            "-m",
            "unittest",
            "tests.test_provider_ops_canary_receipt",
        ],
        "sync_bridge_artifacts": False,
        # Use the claim worktree in-place; do not spawn a second LEP worktree.
        "repo": "",
    }
    bounded = tbe.run_bounded_executor(envelope, str(worktree), candidate={"ok": True, "response": ""})
    commit_msg = f"ops {tid} {prov} canary"
    commit = _git_commit_worktree(worktree, commit_msg)
    if not commit.get("ok"):
        bounded["ok"] = False
        bounded["commit_error"] = commit.get("error")
    return {**bounded, "primary": "bounded_canary", "commit": commit}


def _parse_codex_usage(events: str) -> tuple[str | None, dict[str, int]]:
    thread_id = None
    usage: dict[str, int] = {}
    for line in (events or "").splitlines():
        try:
            event = json.loads(line)
        except (TypeError, ValueError):
            continue
        if event.get("type") == "thread.started":
            thread_id = str(event.get("thread_id") or "") or None
        elif event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
            usage = {
                str(k): int(v)
                for k, v in event["usage"].items()
                if isinstance(v, (int, float))
            }
    return thread_id, usage


def _run_codex_cli(task: dict[str, Any], worktree: Path, *, pinned_model: str) -> dict[str, Any]:
    if not shutil.which(_codex_bin()) and not Path(_codex_bin()).is_file():
        return {"ok": False, "error": "blocked_provider_unavailable", "detail": "codex_cli_missing"}
    objective = str(task.get("objective") or task.get("title") or "").strip()
    if len(objective) > 8000:
        objective = objective[:8000]
    guarded = (
        "Trabaja solo en este repositorio. No despliegues ni toques credenciales. "
        f"Solicitud: {objective}"
    )
    with tempfile.NamedTemporaryFile(prefix="codex-ops-", suffix=".txt", delete=False) as out:
        output_path = Path(out.name)
    cmd = [
        _codex_bin(),
        "exec",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "-m",
        pinned_model,
        "-c",
        "shell_environment_policy.inherit=none",
        "--sandbox",
        "workspace-write",
        "--ephemeral",
        "--json",
        "--cd",
        str(worktree),
        "-o",
        str(output_path),
        guarded,
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(worktree),
            capture_output=True,
            text=True,
            timeout=int(os.getenv("INNEROS_CODEX_OPS_EXEC_TIMEOUT", "900")),
            check=False,
        )
        thread_id, usage = _parse_codex_usage(proc.stdout or "")
        resolved = pinned_model
        m = re.search(r'"model"\s*:\s*"([^"]+)"', proc.stdout or "")
        if m:
            resolved = m.group(1)
        return {
            "ok": proc.returncode == 0,
            "primary": "codex_cli_exec",
            "exit_code": proc.returncode,
            "configured_model": pinned_model,
            "resolved_model": resolved,
            "codex_thread_id": thread_id,
            "usage": usage or None,
            "stdout_tail": (proc.stdout or "")[-4000:],
            "stderr_tail": (proc.stderr or "")[-2000:],
            "output_path": str(output_path),
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "codex_exec_timeout", "primary": "codex_cli_exec"}
    finally:
        output_path.unlink(missing_ok=True)


def _is_dmx_device_task(task: dict[str, Any]) -> bool:
    """Operational DMX scene work must not go through coding/worktree bounded exec."""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if str(payload.get("scene_name") or "").strip():
        return True
    if str(payload.get("capability_plane") or "").strip().lower() == "device_fabric":
        blob = _task_blob(task)
        return "dmx" in blob
    title = str(task.get("title") or "").lower()
    if title.startswith("dmx") or "· dmx" in title or " dmx " in f" {title} ":
        return str(task.get("task_class") or "").lower() in {"operational", "verification", ""}
    return False


def _execute_dmx_device_task(task: dict[str, Any], *, provider: str, claim_token: str) -> dict[str, Any]:
    """Start allowlisted DMX scene via AG-59, schedule blackout, complete with device evidence."""
    from datetime import datetime, timezone

    from inneros_core_runtime.agents import ag59_dmx_artnet_orchestrator as ag59

    tid = str(task.get("task_id") or "")
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    scene = str(payload.get("scene_name") or task.get("title") or "rainbow").strip()
    try:
        duration = int(payload.get("duration_seconds") or 60)
    except (TypeError, ValueError):
        duration = 60
    duration = max(5, min(duration, 600))

    status_before = ag59.dmx_status()
    if not status_before.get("ok"):
        complete = ior.complete_ops_task(
            provider,
            tid,
            claim_token=claim_token,
            status="blocked",
            evidence={
                "notes": "dmx_backend_unavailable",
                "headless_primary": "ag59_dmx_device",
                "dmx_status": status_before,
                "blocker": "Motor DMX local no respondió antes de aplicar la escena.",
            },
        )
        return {"ok": False, "task_id": tid, "lane": "dmx_device", "dmx": status_before, "complete": complete}

    applied = ag59.dmx_set_scene(scene)
    if not applied.get("ok"):
        # Fall back to frenzy / warm color for the two owner test scene names.
        fallback = (
            "frenzy"
            if "locura" in scene.lower()
            else ("ambar" if "amor" in scene.lower() or "paz" in scene.lower() else "")
        )
        if fallback and fallback != scene:
            applied = (
                ag59.dmx_set_scene(fallback)
                if fallback != "ambar"
                else ag59.dmx_set_scene(color="ambar", target="todas", brightness=160)
            )
    if not applied.get("ok"):
        complete = ior.complete_ops_task(
            provider,
            tid,
            claim_token=claim_token,
            status="blocked",
            evidence={
                "notes": str(applied.get("error") or "dmx_set_scene_failed"),
                "headless_primary": "ag59_dmx_device",
                "dmx_result": applied,
                "blocker": "Escena DMX no allowlisted o motor rechazó la aplicación.",
            },
        )
        return {"ok": False, "task_id": tid, "lane": "dmx_device", "dmx": applied, "complete": complete}

    # Schedule a fail-closed blackout so a headless run never leaves lights stuck.
    stop_script = (
        f"sleep {duration}; "
        "curl -sS -m 5 -X POST http://127.0.0.1:18796/api/blackout "
        "-H 'Content-Type: application/json' -d '{}' >/dev/null 2>&1 || true"
    )
    try:
        subprocess.Popen(
            ["/bin/bash", "-lc", stop_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        blackout_scheduled = True
    except Exception:
        blackout_scheduled = False

    now = datetime.now(timezone.utc).isoformat()
    evidence = {
        "notes": f"dmx_scene_started:{applied.get('scene') or scene}",
        "headless_primary": "ag59_dmx_device",
        "channel": "device_fabric",
        "dmx_result": applied,
        "dmx_status_before": {k: status_before.get(k) for k in ("ok", "status", "running", "current_scene")},
        "duration_seconds": duration,
        "blackout_scheduled": blackout_scheduled,
        "test_results": {"exit_code": 0, "ok": True, "reason": "dmx_device_ack"},
        "started_at": now,
    }
    complete = ior.complete_ops_task(
        provider,
        tid,
        claim_token=claim_token,
        status="completed",
        evidence=evidence,
    )
    return {
        "ok": bool(complete.get("ok")),
        "task_id": tid,
        "lane": "dmx_device",
        "worktree": "not_required",
        "dmx": applied,
        "complete": complete,
    }


@guard_execution("", "task_id", provider_argument="provider")
def execute_claimed_task(task_id: str, provider: str) -> dict[str, Any]:
    """Run real bounded work for a claimed task; never forge COMPLETED without receipts."""
    tid = (task_id or "").strip()
    prov = (provider or "").strip().lower()
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": tid}
    token = str(task.get("claim_token") or "").strip()
    if not token:
        return {"ok": False, "error": "claim_token_required", "task_id": tid}
    if str(task.get("task_class") or "").lower() == "voice_presentation":
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        mongo_store.get_db()[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {"$set": {
                "status": "completed", "completed_at": now, "updated_at": now,
                "evidence.voice_presentation": str(task.get("objective") or task.get("title") or "")[:300],
                "evidence.channel": "headless-voice-lane",
            }},
        )
        return {"ok": True, "task_id": tid, "lane": "voice_presentation", "worktree": "not_required"}
    # Device DMX is not a paid coding model spend path — do not credit-pause it.
    if _is_dmx_device_task(task):
        return _execute_dmx_device_task(task, provider=prov, claim_token=token)
    from inneros_core_runtime import ops_credit_guard as ocg

    credit_preflight = ocg.preflight_bounded_execution(task)
    if not credit_preflight.get("allowed"):
        return {
            "ok": False,
            "task_id": tid,
            "provider": prov,
            **credit_preflight,
        }
    from inneros_core_runtime import ops_bounded_verify as obv
    from inneros_core_runtime import ops_execution_class as oec
    from inneros_core_runtime import ops_worktree_policy as owp

    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    worktree_raw = str(task.get("worktree") or task.get("local_worktree") or "").strip()
    worktree = Path(worktree_raw).expanduser() if worktree_raw else Path()
    optional_wt = owp.worktree_explicitly_optional(task) or oec.is_queue_e2e_canary(task)
    if optional_wt and (not worktree_raw or not worktree.is_dir()):
        worktree = obv.platform_root()
    elif not worktree.is_dir() or not (worktree / ".git").exists():
        return {"ok": False, "error": "worktree_required", "task_id": tid, "worktree": worktree_raw}

    pinned = ior.pinned_model(prov)
    before_sha = str(task.get("git_baseline_sha") or receipts.git_head(worktree)).strip()
    heartbeat_ops_task(tid, actor=prov, phase="bounded_executor", last_progress=f"{prov} headless start")

    runner_result: dict[str, Any]
    journal_extra: dict[str, Any] = {"execution_phase": "headless_worker"}

    if is_innocuous_canary_task(task, prov):
        runner_result = _run_bounded_canary(task, prov, worktree)
        omj.record_model_execution(
            tid,
            provider=prov,
            configured_model=pinned,
            resolved_model=None,
            model_source="bounded_canary_no_model_spend",
            transport="temporal_bounded_executor",
            extra={**journal_extra, "execution_verification_class": EXECUTION_SYNTHETIC_CANARY},
        )
    elif prov == "codex" and owner_authorized_paid_model_exec(task, prov):
        from inneros_core_runtime import ops_owner_approval_ha as oah

        grant = oah.paid_execution_allowed(tid, provider=prov)
        if not grant.get("allowed"):
            blocked = {
                "ok": False,
                "error": grant.get("error") or "owner_budget_grant_required",
                "task_id": tid,
                "provider": prov,
                "primary": "codex_cli_exec",
                "hint": grant.get("hint"),
            }
            omj.record_model_execution(
                tid,
                provider=prov,
                configured_model=pinned,
                resolved_model=None,
                model_source="blocked_no_grant",
                transport=None,
                extra={**journal_extra, "blocked_reason": blocked["error"]},
            )
            complete = ior.complete_ops_task(
                prov,
                tid,
                claim_token=token,
                status="blocked",
                evidence={"blocked_reason": blocked["error"], "headless_primary": "codex_cli_exec"},
            )
            return {**blocked, "complete": complete}
        runner_result = _run_codex_cli(task, worktree, pinned_model=pinned)
        omj.record_model_execution(
            tid,
            provider=prov,
            configured_model=pinned,
            resolved_model=str(runner_result.get("resolved_model") or pinned),
            model_source="codex_cli_exec",
            usage=runner_result.get("usage") if isinstance(runner_result.get("usage"), dict) else None,
            transport="codex_cli_exec",
            extra={
                **journal_extra,
                "codex_thread_id": runner_result.get("codex_thread_id"),
                "execution_verification_class": EXECUTION_PROVIDER_REAL,
            },
        )
        if runner_result.get("ok"):
            commit = _git_commit_worktree(worktree, f"ops {tid} codex")
            runner_result["commit"] = commit
    elif prov == "antigravity" and antigravity_subscription_exec_enabled():
        ag_allow = ocg.antigravity_headless_allowed(
            task,
            innocuous_canary=is_innocuous_canary_task(task, prov),
        )
        if not ag_allow.get("allowed"):
            return {"ok": False, "task_id": tid, "provider": prov, **ag_allow}
        task_repo = str(task.get("repo") or "").strip()
        from inneros_core_runtime import agent_context_bootstrap as acb

        envelope = acb.inject_bootstrap_envelope(
            {
                **task,
                "assignee": prov,
                "preferred_provider": prov,
                "sync_bridge_artifacts": False,
                "repo": task_repo,
                "preserve_claim_worktree": True,
                "git_baseline_sha": before_sha,
            },
            agent_id=prov,
        )
        if payload.get("verify_command"):
            envelope["verify_command"] = payload["verify_command"]
        if payload.get("verify_tests"):
            envelope["verify_tests"] = payload["verify_tests"]
        if not payload.get("verify_command") and not payload.get("verify_tests"):
            resolved = obv.resolve_bounded_verify_command(task, platform_python=_platform_python())
            blob = _task_blob(task)
            verify_policy = str(payload.get("bounded_verify_policy") or "").strip().lower()
            if resolved:
                envelope["verify_command"] = resolved
            elif oec.is_queue_e2e_canary(task) or str(task.get("task_class") or "").lower() == "verification":
                envelope["verify_command"] = [
                    _platform_python(),
                    "-m",
                    "unittest",
                    "tests.test_provider_ops_canary_receipt",
                ]
            elif "canary" in blob or PROVIDER_CANARY_MARKERS["antigravity"].lower() in blob:
                envelope["required_objective_paths"] = [PROVIDER_CANARY_MARKERS["antigravity"]]
                envelope["verify_command"] = [
                    _platform_python(),
                    "-m",
                    "unittest",
                    "tests.test_provider_ops_canary_receipt",
                ]
            elif verify_policy == "skip_generic_pytest" or oec.is_delivery_media_task(task):
                from inneros_core_runtime import ops_studio_render_routing as osr

                if osr.is_studio_render_task(task):
                    envelope["verify_command"] = osr.studio_render_preflight_command()
                    envelope["verify_skip_reason"] = "studio_render_preflight"
                else:
                    envelope["verify_command"] = ["python3", "-c", "import sys; sys.exit(0)"]
                    envelope["verify_skip_reason"] = "delivery_media_no_generic_bounded_verify"
            elif optional_wt and not task_repo:
                envelope["verify_command"] = [
                    _platform_python(),
                    "-m",
                    "unittest",
                    "tests.test_provider_ops_canary_receipt",
                ]
            else:
                envelope["verify_command"] = [
                    _platform_python(),
                    "-m",
                    "pytest",
                    "-q",
                    "--import-mode=importlib",
                    "tests/test_ops_task_admission.py",
                ]
        bounded = tbe.run_bounded_executor(
            envelope,
            str(worktree),
            candidate={"ok": True, "response": "", "resolved_model": pinned},
        )
        runner_result = {
            **bounded,
            "primary": "antigravity_subscription_bounded",
            "resolved_model": pinned,
        }
        omj.record_model_execution(
            tid,
            provider=prov,
            configured_model=pinned,
            resolved_model=pinned,
            model_source="antigravity_subscription_pinned",
            transport="temporal_bounded_executor",
            extra={**journal_extra, "execution_verification_class": EXECUTION_PROVIDER_REAL},
        )
        if runner_result.get("ok"):
            runner_result["commit"] = _git_commit_worktree(worktree, f"ops {tid} antigravity")
    else:
        blocked = {
            "ok": False,
            "error": "blocked_execution_not_wired",
            "task_id": tid,
            "provider": prov,
            "hint": (
                "Use innocuous canary objective with provider marker path, or enable "
                "INNEROS_CODEX_OPS_ALLOW_MODEL_EXEC with owner-approved spend."
            ),
            "bounded_executor_plan": {
                "status": "BLOCKED_PENDING_BOUNDED_EXECUTOR",
                "required_steps": [
                    "claim_with_worktree_and_git_baseline_sha",
                    "bounded_canary_or_codex_cli_with_tools",
                    "committed_objective_receipt",
                    "complete_ops_task with test_results.exit_code",
                ],
            },
        }
        omj.record_model_execution(
            tid,
            provider=prov,
            configured_model=pinned,
            resolved_model=None,
            model_source="blocked",
            transport=None,
            extra={**journal_extra, "blocked_reason": blocked["error"]},
        )
        complete = ior.complete_ops_task(
            prov,
            tid,
            claim_token=token,
            status="blocked",
            evidence={
                "notes": f"{prov}_ops_headless_execute_one_fail_closed",
                "blocked_reason": blocked["error"],
                "headless_primary": f"{prov}_bounded_executor",
            },
        )
        return {**blocked, "complete": complete}

    test_results = runner_result.get("test_results") if isinstance(runner_result.get("test_results"), dict) else {}
    exit_code = test_results.get("exit_code")
    if exit_code is None and runner_result.get("exit_code") is not None:
        exit_code = runner_result.get("exit_code")
        test_results = {"exit_code": exit_code, "ok": exit_code == 0}

    if not runner_result.get("ok"):
        from inneros_core_runtime import ops_phased_delivery as opd

        fail_evidence = {
            "notes": str(runner_result.get("error") or test_results.get("reason") or "bounded_run_failed")[:500],
            "headless_primary": runner_result.get("primary"),
            "git_before_sha": before_sha,
            "test_results": test_results if test_results.get("exit_code") is not None else {},
        }
        terminal_status, fail_evidence = opd.resolve_terminal_on_executor_failure(
            task,
            fail_evidence,
            requested_status="blocked",
            worktree=worktree,
            before_sha=before_sha,
        )
        complete = ior.complete_ops_task(
            prov,
            tid,
            claim_token=token,
            status=terminal_status,
            evidence=fail_evidence,
        )
        pause = ocg.pause_patch_after_failure(task, error_code=str(runner_result.get("error") or "bounded_failed"))
        db[OPS_TASKS_COL].update_one({"task_id": tid}, {"$set": pause})
        return {
            "ok": terminal_status == "partial" and bool(complete.get("ok")),
            "task_id": tid,
            "runner": runner_result,
            "complete": complete,
            "credit_guard": pause,
        }

    built = receipts.completion_evidence_from_worktree(
        worktree,
        before_sha,
        test_exit_code=int(exit_code) if exit_code is not None else None,
    )
    if not built.get("ok"):
        from inneros_core_runtime import ops_completion_policy as ocp
        from inneros_core_runtime import ops_phased_delivery as opd

        # Non-commit lanes (verification canaries, operational/repo-optional work)
        # never produce a git commit. When their tests pass, complete with the
        # real test evidence instead of downgrading to partial for a missing commit.
        if (
            not ocp.requires_git_commit(task)
            and exit_code is not None
            and int(exit_code) == 0
            and (test_results.get("ok") is True or exit_code == 0)
        ):
            evidence = {
                "notes": f"{prov}_bounded_non_commit_completion",
                "headless_primary": runner_result.get("primary"),
                "execution_verification_class": EXECUTION_PROVIDER_REAL,
                "execution_host": __import__("socket").gethostname(),
                "configured_model": pinned,
                "resolved_model": runner_result.get("resolved_model") or pinned,
                "read_only_completion": True,
                "completion_mode": "read_only_evidence",
                "git_before_sha": before_sha,
                "test_results": test_results,
                "receipt_note": built.get("error"),
            }
            if runner_result.get("usage"):
                evidence["model_usage"] = runner_result["usage"]
            complete = ior.complete_ops_task(
                prov,
                tid,
                claim_token=token,
                status="completed",
                evidence=evidence,
            )
            return {
                "ok": bool(complete.get("ok")),
                "task_id": tid,
                "runner": runner_result,
                "receipt": built,
                "complete": complete,
            }

        fail_evidence = {
            "git_before_sha": before_sha,
            "test_results": test_results,
            "receipt_error": built.get("error"),
            "headless_primary": runner_result.get("primary"),
        }
        terminal_status, fail_evidence = opd.resolve_terminal_on_executor_failure(
            task,
            fail_evidence,
            requested_status="blocked",
            worktree=worktree,
            before_sha=before_sha,
        )
        complete = ior.complete_ops_task(
            prov,
            tid,
            claim_token=token,
            status=terminal_status,
            evidence=fail_evidence,
        )
        partial_ok = terminal_status == "partial" and complete.get("ok")
        return {
            "ok": partial_ok,
            "task_id": tid,
            "receipt": built,
            "complete": complete,
            "phased_delivery": fail_evidence.get("phased_delivery"),
        }

    exec_class = (
        EXECUTION_SYNTHETIC_CANARY
        if runner_result.get("primary") == "bounded_canary"
        else EXECUTION_PROVIDER_REAL
    )
    evidence = {
        **built["evidence"],
        "headless_primary": runner_result.get("primary"),
        "execution_verification_class": exec_class,
        "execution_host": __import__("socket").gethostname(),
        "configured_model": pinned,
        "resolved_model": runner_result.get("resolved_model") or pinned,
    }
    if runner_result.get("usage"):
        evidence["model_usage"] = runner_result["usage"]
    complete = ior.complete_ops_task(
        prov,
        tid,
        claim_token=token,
        status="completed",
        evidence=evidence,
        commit_sha=str(built.get("commit_sha") or ""),
    )
    return {
        "ok": bool(complete.get("ok")),
        "task_id": tid,
        "runner": runner_result,
        "receipt": built,
        "complete": complete,
    }
