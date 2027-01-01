"""Bounded 1-to-N ops task scheduler for InnerOS dev swarm.

This module intentionally does not run arbitrary shell. It turns approved
``ralfia_ops_tasks`` into durable worker records through one canonical control
plane: fetch once per repo/batch, resolve an immutable base SHA, create isolated
worktrees from that SHA, then execute implementation/test/repair locally.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from raphiia_openai import capacity_governor_vnext, coordination_live, dev_swarm_watchdog, durable_coordination_spine, local_execution_plane, local_model_router, mongo_store, project_runtime_registry
from inneros_core_runtime import coordination_liveness, dev_swarm_dispatch_reconcile
from inneros_core_runtime.execution_resource_guard import guard_execution

SCHEDULER_STATE_KEY = "dev_swarm_scheduler"
WORKERS_COL = "ralfia_dev_swarm_workers"
EXECUTOR_VERSION = "autonomous_impl_v11_strict_output_recovery"
executor_version = EXECUTOR_VERSION
DEFAULT_MAX_CONCURRENT = 4
STALE_WORKER_SECONDS = int(os.getenv("DEV_SWARM_STALE_WORKER_SECONDS", "300"))
STALE_PROGRESS_SECONDS = 1800
STALE_OPS_TASK_SECONDS = 6 * 3600
MAX_STALE_RECLAIMS = 2
MAX_AUTOMATED_TASK_DISPATCH_ATTEMPTS = 3  # Per OPS task, not per worker generation.
MAX_MODEL_OUTPUT_ATTEMPTS = 2
MODEL_OUTPUT_MAX_TOKENS = 1536
MODEL_OUTPUT_MAX_FILES = 2
MODEL_OUTPUT_MAX_TOTAL_CHARS = 2_800


def _effective_model_output_max_tokens() -> int:
    """Return runtime output token cap for local code generation.

    Preserves MODEL_OUTPUT_MAX_TOKENS (1536) as the guardrail floor while giving
    large local models (e.g. AMD Qwen3-Coder-30B with 32K context) enough room
    (default 3072) to close multi-file JSON responses without mid-string truncation.
    """
    raw = os.getenv("DEV_SWARM_MODEL_MAX_TOKENS", "3072")
    try:
        parsed = int(raw)
    except (TypeError, ValueError):
        parsed = 3072
    return max(MODEL_OUTPUT_MAX_TOKENS, min(parsed, 4096))


def _build_repair_prompt(
    *,
    task_id: str,
    repo: str,
    objective: str,
    path_contract: str,
    repair_instructions: str,
    architecture_context: str = "",
) -> str:
    """Build a bounded repair prompt that retains repo, objective, and path scope."""
    arch_block = f"\nARCHITECTURE CONTEXT:\n{architecture_context[:700]}\n" if architecture_context.strip() else ""
    return (
        f"Your previous code generation attempt for task '{task_id}' in repository '{repo}' "
        "could not be parsed into valid file writes.\n"
        f"TASK:\n{objective[:1000]}\n\n"
        f"PATH CONTRACT:\n{path_contract}\n"
        f"{arch_block}\n"
        f"REQUIRED FIX:\n{repair_instructions}\n\n"
        f"Keep the JSON compact and complete: at most {MODEL_OUTPUT_MAX_FILES} files "
        f"(1 concise product module + 1 focused unittest file) and under {MODEL_OUTPUT_MAX_TOTAL_CHARS} "
        "total content characters so the JSON closes cleanly without truncation.\n"
        "Return ONLY a single raw JSON object matching this exact schema (no markdown formatting, no conversational text):\n"
        '{\n  "summary": "Brief explanation",\n  "files": [\n    {"path": "repo/relative/path.ext", "content": "full source code"}\n  ]\n}'
    )
MAX_AUTONOMOUS_DELETIONS_PER_FILE = 800
MAX_AUTONOMOUS_DELETION_RATIO = 3.0
MAX_FIXTURE_CONTROL_PLANE_DELETIONS = 50
CAPACITY_STATE_KEY = "dev_swarm_capacity_governor"
ELIGIBLE_STATUSES = ("proposed",)
OPS_TERMINAL_STATUSES = frozenset({"blocked", "completed", "cancelled", "failed"})
_IN_FLIGHT_NON_INVALID_REASONS = frozenset(
    {
        "dev_swarm_dispatch_budget_exhausted",
        "status_not_proposed",
        "coordination_liveness_cooldown_active",
    }
)
PRIORITY_ORDER = {"critical": 0, "p0": 1, "p1": 2, "normal": 3, "p2": 4, "low": 5}
SAFE_INNEROS_REPO = "Rafa-Innerchispa/innerops-agentic-platform"
ALLOWED_ASSIGNEES = {"codex", "chatgpt", "antigravity", "cursor", "ralfia", "gemini", "dev_swarm", "inneros_orchestrator"}
TERMINAL_EXECUTOR_STATUSES = {"executed", "needs_implementation", "failed", "blocked"}
LEGACY_SAFE_TASK_IDS = {
    "ops_e7cacfc4a525",
    "ops_ca2281d54189",
    "ops_4afe0b330d8a",
    "ops_f61caab418a2",
}
CRITICAL_CONTROL_PLANE_PATHS = {
    "platform/inneros_core_runtime/dev_swarm_scheduler.py",
    "platform/inneros_core_runtime/local_execution_plane.py",
    "platform/inneros_core_runtime/coordination_live.py",
    "platform/inneros_core_runtime/durable_coordination_spine.py",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        text = str(value).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _dev_swarm_dispatch_budget_exhausted(task: dict[str, Any]) -> bool:
    """Bound retries across worker/worktree generations, fail-closed on bad counters."""
    try:
        attempts = max(0, int(task.get("attempt_count") or 0))
        reclaims = max(0, int(task.get("dev_swarm_stale_reclaim_count") or 0))
    except (TypeError, ValueError, OverflowError):
        return True
    return attempts >= MAX_AUTOMATED_TASK_DISPATCH_ATTEMPTS or reclaims >= MAX_STALE_RECLAIMS


def _db():
    return mongo_store.get_db()


def _record_watchdog_anomaly_safe(anomaly: dict[str, Any], repair_task_id: str = "ops_e85143bd8ffc", db: Any | None = None) -> None:
    try:
        dev_swarm_watchdog.record_anomaly(anomaly, repair_task_id=repair_task_id, actor="dev_swarm_reconciler", db=db)
    except Exception:
        pass


def _publish_dev_swarm_event(
    event_type: str,
    *,
    task: dict[str, Any] | None = None,
    worker: dict[str, Any] | None = None,
    task_id: str = "",
    repo: str = "",
    status: str = "",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Emit durable scheduler evidence without making scheduling depend on it."""
    task = task or {}
    worker = worker or {}
    try:
        return durable_coordination_spine.publish_event(
            event_type,
            actor="dev_swarm",
            task_id=str(task_id or task.get("task_id") or worker.get("task_id") or ""),
            correlation_id=str(task.get("correlation_id") or ((worker.get("launch") or {}).get("plan") or {}).get("correlation_id") or ""),
            repo=str(repo or task.get("repo") or worker.get("repo") or task.get("related_project") or ""),
            provider=str(task.get("preferred_provider") or "local-amd-5"),
            model=str(task.get("preferred_model") or ""),
            status=status or str(task.get("status") or worker.get("status") or ""),
            payload=payload or {},
        )
    except Exception as exc:
        try:
            mongo_store.log_sync(
                "dev_swarm_durable_event_failed",
                event_type=event_type,
                task_id=task_id or task.get("task_id") or worker.get("task_id"),
                repo=repo or task.get("repo") or worker.get("repo"),
                error=str(exc)[:500],
            )
        except Exception:
            pass
        return None


def _state() -> dict[str, Any]:
    doc = mongo_store.get_coordination_state(SCHEDULER_STATE_KEY)
    state = dict(doc.get("state") or {}) if doc.get("ok") else {}
    state.pop("_id", None)
    state.pop("key", None)
    state.setdefault("enabled", False)
    state.setdefault("max_concurrent", DEFAULT_MAX_CONCURRENT)
    state.setdefault("primary_node", "amd")
    state.setdefault("secondary_node", "intel")
    return state


def _save_state(patch: dict[str, Any]) -> dict[str, Any]:
    state = _state()
    state.update(patch)
    state["updated_at"] = _now()
    mongo_store.upsert_coordination_state(key=SCHEDULER_STATE_KEY, data=state)
    return state


def _read_meminfo() -> dict[str, int]:
    data: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                data[parts[0].rstrip(":")] = int(parts[1]) * 1024
    except Exception:
        pass
    return data


def _gpu_snapshot() -> dict[str, Any]:
    nvidia = shutil.which("nvidia-smi")
    if nvidia:
        try:
            proc = subprocess.run(
                [
                    nvidia,
                    "--query-gpu=utilization.gpu,memory.total,memory.used,temperature.gpu,power.draw",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                capture_output=True,
                timeout=5,
            )
            if proc.returncode == 0:
                rows = []
                for line in proc.stdout.splitlines():
                    cols = [x.strip() for x in line.split(",")]
                    if len(cols) >= 5:
                        rows.append({
                            "backend": "nvidia",
                            "util_percent": float(cols[0] or 0),
                            "vram_total_mb": float(cols[1] or 0),
                            "vram_used_mb": float(cols[2] or 0),
                            "temperature_c": float(cols[3] or 0),
                            "power_w": float(cols[4] or 0),
                        })
                return {"ok": True, "gpus": rows}
        except Exception as exc:
            return {"ok": False, "backend": "nvidia", "error": str(exc)}
    rocm = shutil.which("rocm-smi")
    if rocm:
        try:
            proc = subprocess.run([rocm, "--showuse", "--showmemuse", "--showtemp"], text=True, capture_output=True, timeout=8)
            return {"ok": proc.returncode == 0, "backend": "rocm", "raw": proc.stdout[-4000:], "error": proc.stderr[-1000:]}
        except Exception as exc:
            return {"ok": False, "backend": "rocm", "error": str(exc)}
    return {"ok": False, "backend": "none", "gpus": []}


def sample_capacity(node: str | None = None, simulated_load: dict[str, Any] | None = None) -> dict[str, Any]:
    """Sample local resource capacity without using an LLM."""
    mem = _read_meminfo()
    total = int(mem.get("MemTotal") or 0)
    available = int(mem.get("MemAvailable") or 0)
    swap_total = int(mem.get("SwapTotal") or 0)
    swap_free = int(mem.get("SwapFree") or 0)
    load = os.getloadavg() if hasattr(os, "getloadavg") else (0.0, 0.0, 0.0)
    disk = shutil.disk_usage(str(Path.home()))
    cores = os.cpu_count() or 1
    cpu_load_ratio = max(0.0, float(load[0]) / max(1, cores))
    ram_used_ratio = 1.0 - (available / total) if total else 0.0
    if simulated_load:
        if "cpu_load_ratio" in simulated_load:
            cpu_load_ratio = float(simulated_load["cpu_load_ratio"])
        if "ram_used_ratio" in simulated_load:
            ram_used_ratio = float(simulated_load["ram_used_ratio"])
    hard_reasons: list[str] = []
    soft_reasons: list[str] = []
    if cpu_load_ratio >= 0.95:
        hard_reasons.append("cpu_hard")
    elif cpu_load_ratio >= 0.82:
        soft_reasons.append("cpu_soft")
    if ram_used_ratio >= 0.92:
        hard_reasons.append("ram_hard")
    elif ram_used_ratio >= 0.80:
        soft_reasons.append("ram_soft")
    if disk.free < 10 * 1024 * 1024 * 1024:
        soft_reasons.append("disk_low")
    base = max(1, min(12, cores // 2 or 1))
    if hard_reasons:
        recommended_total = 0
    elif soft_reasons:
        recommended_total = max(1, min(base, 2))
    else:
        recommended_total = base
    snapshot = {
        "ok": True,
        "version": EXECUTOR_VERSION,
        "node": node or os.uname().nodename if hasattr(os, "uname") else (node or "local"),
        "sampled_at": _now(),
        "cpu": {"cores": cores, "load1": load[0], "load5": load[1], "load15": load[2], "load_ratio": round(cpu_load_ratio, 3)},
        "memory": {"total_bytes": total, "available_bytes": available, "used_ratio": round(ram_used_ratio, 3)},
        "swap": {"total_bytes": swap_total, "free_bytes": swap_free},
        "disk": {"path": str(Path.home()), "total_bytes": disk.total, "free_bytes": disk.free},
        "gpu": _gpu_snapshot(),
        "limits": {"soft_cpu_ratio": 0.82, "hard_cpu_ratio": 0.95, "soft_ram_ratio": 0.80, "hard_ram_ratio": 0.92},
        "recommendation": {
            "configured_max_total": 12,
            "recommended_concurrency_total": recommended_total,
            "coding_inference": min(recommended_total, 4),
            "tests_build": min(recommended_total, max(1, cores // 2)),
            "browser_review": min(recommended_total, 2),
            "throttled": bool(soft_reasons or hard_reasons),
            "reasons": hard_reasons + soft_reasons,
        },
    }
    snapshot = capacity_governor_vnext.enrich_capacity_snapshot(snapshot, active_worker_count=0)
    mongo_store.upsert_coordination_state(key=CAPACITY_STATE_KEY, data=snapshot)
    return snapshot


def capacity_status(simulated_load: dict[str, Any] | None = None) -> dict[str, Any]:
    current = sample_capacity(simulated_load=simulated_load)
    active = _db()[WORKERS_COL].count_documents(_active_worker_query())
    current = capacity_governor_vnext.enrich_capacity_snapshot(current, active_worker_count=active)
    recommended = int((current.get("recommendation") or {}).get("recommended_concurrency_total") or 0)
    current["workers"] = {"active_worker_count": active}
    current["recommendation"]["admittable_now"] = max(0, recommended - active)
    return current


def _priority_key(task: dict[str, Any]) -> tuple[int, str]:
    return (PRIORITY_ORDER.get(str(task.get("priority") or "normal").lower(), 9), str(task.get("created_at") or ""))


def _task_doc(task_id: str) -> dict[str, Any] | None:
    return _db()[coordination_live.OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0})


def _worker_worktree(worker: dict[str, Any]) -> str | None:
    launch = worker.get("launch") or {}
    worktree = launch.get("worktree") if isinstance(launch, dict) else None
    if isinstance(worktree, dict):
        return worktree.get("worktree")
    return None


def _worker_objective(worker: dict[str, Any], task: dict[str, Any] | None) -> str:
    if task:
        payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
        objective = str(task.get("objective") or payload.get("objective") or "").strip()
        lines = [str(task.get("title") or "")]
        if objective:
            lines.extend(["", objective])
        checklist = task.get("checklist") or []
        if checklist:
            lines.append("")
            lines.extend(str(item) for item in checklist)
        return "\n".join(lines).strip()
    plan = ((worker.get("launch") or {}).get("plan") or {}) if isinstance(worker.get("launch"), dict) else {}
    return str(plan.get("objective") or worker.get("task_id") or "").strip()


CANONICAL_REPO_HINTS = {
    "innerops-agentic-platform": SAFE_INNEROS_REPO,
    "inneros-coordination": SAFE_INNEROS_REPO,
    "health-os": "Rafa-Innerchispa/health-os",
    "innerspark-workforce-ai": "Rafa-Innerchispa/innerspark-workforce-ai",
    "hyperloom-r9700-experimental": "Rafa-Innerchispa/hyperloom-r9700-experimental",
    "inneros-webmcp": "Rafa-Innerchispa/inneros-webmcp",
    "inneros-physical-guardian": "Rafa-Innerchispa/inneros-physical-guardian",
    "inneros-voiceops-assemblyai": "Rafa-Innerchispa/inneros-voiceops-assemblyai",
    "inneros-forensic-replay": "Rafa-Innerchispa/inneros-forensic-replay",
    "innerops-service-ops": "Rafa-Innerchispa/innerops-service-ops",
    "inneros-dmx-engine": "Rafa-Innerchispa/inneros-dmx-engine",
}


WRITE_TASK_CLASSES = {"coding", "code_review", "refactor", "tests", "build", "deployment"}
LOCAL_DEV_SWARM_LANE = "local_dev_swarm"
# Productores legacy: normalizar etiquetas viejas al contrato dev_swarm.
# No muta Mongo; solo la copia en memoria evaluada por _eligible_reason.
LEGACY_PRODUCER_STATUS_MAP = {"queued": "proposed"}
LEGACY_PRODUCER_ASSIGNEE_MAP = {"qwen-coding": "dev_swarm", "qwen_coding": "dev_swarm"}
LEGACY_PRODUCER_LANE_MAP = {"internal": LOCAL_DEV_SWARM_LANE}


def normalize_producer_task(task: dict[str, Any]) -> dict[str, Any]:
    """Mapea etiquetas legacy (queued/qwen-coding/internal) al contrato dev_swarm."""
    normalized = dict(task or {})
    status = str(normalized.get("status") or "").strip().lower()
    if status in LEGACY_PRODUCER_STATUS_MAP:
        normalized["status"] = LEGACY_PRODUCER_STATUS_MAP[status]
    for key in ("assignee", "owner"):
        value = str(normalized.get(key) or "").strip().lower()
        if value in LEGACY_PRODUCER_ASSIGNEE_MAP:
            normalized[key] = LEGACY_PRODUCER_ASSIGNEE_MAP[value]
    lane = str(normalized.get("execution_lane") or "").strip().lower()
    if lane in LEGACY_PRODUCER_LANE_MAP:
        normalized["execution_lane"] = LEGACY_PRODUCER_LANE_MAP[lane]
    payload = normalized.get("payload")
    if isinstance(payload, dict):
        payload_lane = str(payload.get("execution_lane") or "").strip().lower()
        if payload_lane in LEGACY_PRODUCER_LANE_MAP:
            payload = dict(payload)
            payload["execution_lane"] = LEGACY_PRODUCER_LANE_MAP[payload_lane]
            normalized["payload"] = payload
    return normalized


def _registry_resolve_repo(project_id: str = "", repo: str = "") -> str | None:
    try:
        resolved = project_runtime_registry.resolve_project(project_id=project_id or "", repo=repo or "")
    except Exception:
        return None
    if not resolved.get("ok"):
        return None
    project = resolved.get("project") if isinstance(resolved.get("project"), dict) else {}
    value = str((project or {}).get("repo") or resolved.get("repo") or "").strip()
    return value or None


def _structured_repo_binding(task: dict[str, Any]) -> str | None:
    repo = str(task.get("repo") or task.get("repository") or "").strip()
    project_id = str(task.get("project_id") or "").strip()
    if repo:
        if re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+){1,2}", repo):
            return repo
        resolved = _registry_resolve_repo(repo=repo, project_id=project_id)
        if resolved:
            return resolved
        if repo in CANONICAL_REPO_HINTS:
            return CANONICAL_REPO_HINTS[repo]
        return f"Rafa-Innerchispa/{repo}"
    if project_id:
        resolved = _registry_resolve_repo(project_id=project_id)
        if resolved:
            return resolved
        if project_id in CANONICAL_REPO_HINTS:
            return CANONICAL_REPO_HINTS[project_id]
        return f"Rafa-Innerchispa/{project_id}"
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload:
        repo = str(payload.get("repo") or payload.get("repository") or "").strip()
        project_id = str(payload.get("project_id") or "").strip()
        if repo:
            if re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+){1,2}", repo):
                return repo
            resolved = _registry_resolve_repo(repo=repo, project_id=project_id)
            if resolved:
                return resolved
            if repo in CANONICAL_REPO_HINTS:
                return CANONICAL_REPO_HINTS[repo]
            return f"Rafa-Innerchispa/{repo}"
        if project_id:
            resolved = _registry_resolve_repo(project_id=project_id)
            if resolved:
                return resolved
            if project_id in CANONICAL_REPO_HINTS:
                return CANONICAL_REPO_HINTS[project_id]
            return f"Rafa-Innerchispa/{project_id}"
    return None

def _requires_structured_binding(task: dict[str, Any], text: str) -> bool:
    if _is_non_dev_ops_task(task, text):
        return False
    if str(task.get("task_class") or "").lower() in WRITE_TASK_CLASSES:
        return True
    if any(marker in text for marker in ("write", "create files", "crear archivos", "implement", "implementar", "repair", "reparar", "npm ci", "tests", "worktree", "deploy", "activar runtime")):
        return True
    if any(marker in text for marker in ("workforce", "femar", "xprize", "devpost", "cloudflare", "alpaca")):
        return True
    return False


def _execution_lane_for_task(task: dict[str, Any]) -> str:
    tags = {str(item).lower() for item in task.get("tags") or []}
    if "dev_swarm_fixture" in tags:
        return LOCAL_DEV_SWARM_LANE
    value = str(task.get("execution_lane") or "").strip().lower()
    if value:
        return value
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload:
        value = str(payload.get("execution_lane") or "").strip().lower()
        if value:
            return value
    assignee = str(task.get("assignee") or "").strip().lower()
    if assignee == "dev_swarm":
        return LOCAL_DEV_SWARM_LANE
    owner = str(task.get("owner") or "").strip().lower()
    if owner == "dev_swarm" and task.get("dev_swarm_retry_requested"):
        return LOCAL_DEV_SWARM_LANE
    text = _task_search_text(task)
    if "dev swarm" in text or "devswarm" in text:
        return LOCAL_DEV_SWARM_LANE
    return ""


def _repo_from_related_project(task: dict[str, Any]) -> str | None:
    value = str(task.get("related_project") or "").strip()
    if value:
        val_l = value.lower()
        if "inneros" in val_l or "innerops" in val_l or "platform" in val_l:
            if "voiceops" in val_l and "assemblyai" in val_l:
                return "Rafa-Innerchispa/inneros-voiceops-assemblyai"
            if "ambient" in val_l or "amazon" in val_l:
                return "Rafa-Innerchispa/inneros-ambient-guardian-amazon-2026"
            if "alpaca" in val_l:
                return "Rafa-Innerchispa/inneros-alpha-alpaca"
            if "webmcp" in val_l:
                return "Rafa-Innerchispa/inneros-webmcp"
            if "physical" in val_l or "guardian" in val_l:
                return "Rafa-Innerchispa/inneros-physical-guardian"
            if "forensic" in val_l:
                return "Rafa-Innerchispa/inneros-forensic-replay"
            if "dmx" in val_l:
                return "Rafa-Innerchispa/inneros-dmx-engine"
            resolved = _registry_resolve_repo(project_id=value, repo=value)
            if resolved:
                return resolved
            if value in CANONICAL_REPO_HINTS:
                return CANONICAL_REPO_HINTS[value]
            return SAFE_INNEROS_REPO
        if value.startswith("Rafa-Innerchispa/"):
            return value
        resolved = _registry_resolve_repo(project_id=value, repo=value)
        if resolved:
            return resolved
        if value in CANONICAL_REPO_HINTS:
            return CANONICAL_REPO_HINTS[value]
        return f"Rafa-Innerchispa/{value}"
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    value = str((payload or {}).get("related_project") or "").strip()
    if value:
        val_l = value.lower()
        if "inneros" in val_l or "innerops" in val_l or "platform" in val_l:
            if "voiceops" in val_l and "assemblyai" in val_l:
                return "Rafa-Innerchispa/inneros-voiceops-assemblyai"
            if "ambient" in val_l or "amazon" in val_l:
                return "Rafa-Innerchispa/inneros-ambient-guardian-amazon-2026"
            resolved = _registry_resolve_repo(project_id=value, repo=value)
            if resolved:
                return resolved
            if value in CANONICAL_REPO_HINTS:
                return CANONICAL_REPO_HINTS[value]
            return SAFE_INNEROS_REPO
        if value.startswith("Rafa-Innerchispa/"):
            return value
        resolved = _registry_resolve_repo(project_id=value, repo=value)
        if resolved:
            return resolved
        if value in CANONICAL_REPO_HINTS:
            return CANONICAL_REPO_HINTS[value]
        return f"Rafa-Innerchispa/{value}"
    return None

def _explicit_repo_hint(task: dict[str, Any], text: str) -> str | None:
    structured = _structured_repo_binding(task)
    if structured:
        return structured
    related = _repo_from_related_project(task)
    if related:
        return related
    candidates: list[str] = []
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    metadata = task.get("metadata") if isinstance(task.get("metadata"), dict) else {}
    for obj in (payload, metadata):
        for key in ("repo_full_name", "canonical_repo", "target_repo"):
            value = str((obj or {}).get(key) or "").strip()
            if value:
                candidates.append(value)
    for value in candidates:
        if value.startswith("Rafa-Innerchispa/"):
            return value
        lowered = value.lower()
        for marker, repo in CANONICAL_REPO_HINTS.items():
            if marker in lowered:
                return repo
    for marker, repo in CANONICAL_REPO_HINTS.items():
        if marker in text:
            return repo
    for match in re.findall(r"\b(?:rafa-innerchispa|Rafa-Innerchispa)/[A-Za-z0-9_.-]+\b", text, flags=re.IGNORECASE):
        owner, name = match.split("/", 1)
        if owner.lower() == "rafa-innerchispa":
            name = name.rstrip(".,;:)")
            lowered_name = name.lower()
            for marker, repo in CANONICAL_REPO_HINTS.items():
                if marker == lowered_name:
                    return repo
            return f"Rafa-Innerchispa/{name}"
    return None


def _infer_repo(task: dict[str, Any]) -> str | None:
    tags = set(str(x) for x in task.get("tags") or [])
    if "dev_swarm_fixture" in tags:
        return SAFE_INNEROS_REPO
    task_id = str(task.get("task_id") or "")
    if task_id in LEGACY_SAFE_TASK_IDS:
        return SAFE_INNEROS_REPO
    text = _task_search_text(task)
    repo = _explicit_repo_hint(task, text)
    if repo:
        return repo
    if _is_non_dev_ops_task(task, text):
        return None
    current_markers = (
        "inneros",
        "innerops",
        "all things agentic",
        "agentic platform",
        "zkteco",
        "hikvision",
        "vigil",
        "integration guardian",
        "cloudflare",
        "github",
        "gitlab",
        "browser ops",
        "playwright",
        "gcp",
        "google cloud",
        "gemini agent runtime",
        "scheduler 1",
        "autonomous",
        "dev swarm",
        "codex-continuity",
        "parallel-swarm",
        "ralphiia-ecosystem-core",
        "ralphi ia",
        "resource fabric",
        "local execution",
    )
    platform_override_markers = ("innerops", "inneros", "all things agentic", "agentic platform", "dev swarm", "resource fabric", "local execution", "github", "gitlab", "browser ops", "playwright")
    innerops_context = any(marker in text for marker in ("innerops", "all things agentic", "agentic platform"))
    if any(marker in text for marker in ("xprize", "devpost")) and not innerops_context:
        return None
    if "cloudflare" in text and not any(marker in text for marker in ("ag-44", "mcp", "tool", "toolchain", "owner_vault", "provider", "runtime", "local execution")):
        return None
    product_only_markers = (
        "workforce",
        "workforce.pcdoctor.ai",
        "femar",
        "payroll",
        "hr/payroll",
        "pre-nomina",
        "pre-nómina",
        "empleados",
        "marcaciones",
    )
    # A product task that merely says "use Dev Swarm" must not be rewritten as
    # platform work. Product repos need an explicit repo/project policy path.
    if any(marker in text for marker in product_only_markers) and not repo:
        return None
    if any(marker in text for marker in current_markers):
        if any(marker in text for marker in product_only_markers) and not any(marker in text for marker in platform_override_markers):
            return None
        return SAFE_INNEROS_REPO
    return None


def _task_search_text(task: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("title", "correlation_id", "related_project", "project", "kind", "source"):
        parts.append(str(task.get(key) or ""))
    payload = task.get("payload")
    if isinstance(payload, dict):
        for key in ("repo", "repository", "related_project", "project", "task_id", "kind", "source"):
            parts.append(str(payload.get(key) or ""))
    parts.extend(str(item) for item in task.get("checklist") or [])
    parts.extend(str(item) for item in task.get("tags") or [])
    return " ".join(parts).lower()


def _is_non_dev_ops_task(task: dict[str, Any], text: str | None = None) -> bool:
    from inneros_core_runtime import ops_task_admission as ota

    if ota.preserves_dev_swarm_development_intent(task):
        return False
    haystack = text if text is not None else _task_search_text(task)
    from inneros_core_runtime import ops_execution_class as oec

    if oec.preserves_product_coding_despite_email_keywords(task, haystack):
        return False
    tags = {str(item).lower() for item in task.get("tags") or []}
    kind = str(task.get("kind") or "").lower()
    source = str(task.get("source") or "").lower()
    non_dev_tags = {"email", "email_ops", "finance", "funding", "whatsapp", "quoteops", "notion_sync", "calendar"}
    non_dev_markers = (
        "email",
        "imap",
        "gmail",
        "outlook",
        "finanzas",
        "finance",
        "billing",
        "factura",
        "invoice",
        "whatsapp",
        "cotizacion",
        "quoteops",
        "contifico",
    )
    if tags & non_dev_tags:
        return True
    if any(marker in kind for marker in non_dev_markers) or any(marker in source for marker in non_dev_markers):
        return True
    return any(marker in haystack for marker in non_dev_markers) and not any(marker in haystack for marker in ("inneros", "dev swarm", "scheduler", "runtime", "mcp"))


def _has_meaningful_evidence(task: dict[str, Any]) -> bool:
    evidence = task.get("evidence")
    return isinstance(evidence, dict) and bool(evidence)


def _is_webmcp_readonly_noise(task: dict[str, Any], text: str | None = None) -> bool:
    """Identify obsolete WebMCP/A2A smoke pings that should not stay P0."""
    haystack = text if text is not None else _task_search_text(task)
    status = str(task.get("status") or "").lower()
    if status not in {"proposed", "blocked"}:
        return False
    if _has_meaningful_evidence(task):
        return False
    assignee = str(task.get("assignee") or "").lower()
    from_agent = str(task.get("from_agent") or "").lower()
    if from_agent != "a2a" and assignee != "ralfia":
        return False
    correlation_id = str(task.get("correlation_id") or "").lower()
    title = str(task.get("title") or "").lower()
    if not (correlation_id.startswith("wmcp_") or "webmcp" in title or "inneros-webmcp" in haystack):
        return False
    read_only_markers = ("read-only", "read only", "smoke", "ping", "responde ok", "ack desde panel", "inspect the project status")
    implementation_markers = ("implement", "patch", "fix", "deploy", "restart", "auth", "provider", "dmx", "chrome", "bridge")
    return any(marker in haystack for marker in read_only_markers) and not any(marker in haystack for marker in implementation_markers)


def _ready_for_integration_guardian(task: dict[str, Any]) -> bool:
    status = str(task.get("status") or "").lower()
    if status not in {"blocked", "in_progress"}:
        return False
    if str(task.get("owner") or "").lower() != "dev_swarm":
        return False
    snippets = [str(task.get("next_action") or "")]
    for item in task.get("heartbeat_history") or []:
        if isinstance(item, dict):
            snippets.append(str(item.get("next_action") or ""))
    return "pass: ready for integration guardian" in " ".join(snippets).lower()


def classify_coordination_backlog_task(task: dict[str, Any]) -> str | None:
    """Return a durable cleanup bucket for stale/non-dev coordination noise."""
    from inneros_core_runtime import ops_task_admission as ota

    text = _task_search_text(task)
    status = str(task.get("status") or "").lower()
    repair_bucket = ota.coordination_backlog_repair_bucket(task)
    if repair_bucket:
        return repair_bucket
    if ota.email_ops_backlog_hijack_repair_eligible(task):
        return "needs_admission_repair"
    if _is_webmcp_readonly_noise(task, text):
        return "closed_watchdog_noise"
    if _is_non_dev_ops_task(task, text):
        return "email_ops_backlog"
    if _ready_for_integration_guardian(task):
        return "ready_for_integration_guardian"
    if status == "proposed":
        ok, reason, _repo = _eligible_reason(task)
        if not ok and reason in {"blocked_missing_task_binding", "repo_not_inferred"}:
            return "needs_repo_metadata"
        has_repo_contract = bool(
            _structured_repo_binding(task)
            or _repo_from_related_project(task)
            or str(task.get("task_class") or "").lower() in WRITE_TASK_CLASSES
        )
        if not ok and reason.startswith("execution_lane_") and has_repo_contract:
            return "needs_execution_lane"
    return None


def reconcile_coordination_backlog_hygiene(limit: int = 200, dry_run: bool = True) -> dict[str, Any]:
    """Classify stale ops_tasks so old noise stops blocking live planning.

    The reconciliation is conservative: it never deletes records, never touches
    source code, and only terminal-cancels read-only WebMCP smoke pings that
    have no evidence. Other stale/non-dev rows receive a cleanup bucket that
    scheduler_tick already filters.
    """
    db = _db()
    now = _now()
    statuses = [
        "proposed",
        "accepted",
        "in_progress",
        "blocked",
        "awaiting_approval",
        "verification",
        "partial",
        "waiting_for_binding",
        "waiting_for_model_binding",
        "awaiting_cursor_claim",
        "awaiting_codex_claim",
        "awaiting_antigravity_claim",
        "awaiting_gemini_claim",
        "queued",
    ]
    rows = list(
        db[coordination_live.OPS_TASKS_COL]
        .find({"status": {"$in": statuses}}, {"_id": 0})
        .sort("updated_at", -1)
        .limit(max(1, min(int(limit or 200), 500)))
    )
    actions: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for task in rows:
        task_id = str(task.get("task_id") or "")
        if not task_id:
            continue
        bucket = classify_coordination_backlog_task(task)
        if not bucket:
            continue
        counts[bucket] = counts.get(bucket, 0) + 1
        action: dict[str, Any] = {"task_id": task_id, "bucket": bucket, "status": task.get("status")}
        if bucket == "closed_watchdog_noise":
            action["target_status"] = "cancelled"
            action["reason"] = "obsolete_read_only_webmcp_smoke_without_evidence"
            if not dry_run:
                db[coordination_live.OPS_TASKS_COL].update_one(
                    {"task_id": task_id, "status": {"$in": ["proposed", "blocked"]}},
                    {
                        "$set": {
                            "status": "cancelled",
                            "cleanup_bucket": bucket,
                            "coordination_bucket": bucket,
                            "completed_at": now,
                            "updated_at": now,
                            "updated_by": "coordination_backlog_hygiene",
                            "dev_swarm_retry_requested": False,
                            "dev_swarm_last_skip_reason": bucket,
                            "dev_swarm_last_skip_at": now,
                        },
                        "$push": {
                            "state_history": {
                                "from": task.get("status"),
                                "to": "cancelled",
                                "actor": "coordination_backlog_hygiene",
                                "at": now,
                                "reason": "obsolete read-only WebMCP smoke task without evidence",
                            }
                        },
                    },
                )
        else:
            patch: dict[str, Any] = {
                "cleanup_bucket": bucket,
                "coordination_bucket": bucket,
                "cleanup_reviewed_at": now,
                "updated_at": now,
                "updated_by": "coordination_backlog_hygiene",
                "dev_swarm_last_skip_reason": bucket,
                "dev_swarm_last_skip_at": now,
                "dev_swarm_last_skip_repo": None,
            }
            if bucket == "email_ops_backlog":
                patch.update({"task_class": "operational", "execution_lane": "agent_ops", "dev_swarm_retry_requested": False})
            elif bucket == "ready_for_integration_guardian":
                patch.update({"dev_swarm_retry_requested": False})
            elif bucket == "needs_execution_lane":
                patch.update({"dev_swarm_retry_requested": False})
            elif bucket == "needs_admission_repair":
                from inneros_core_runtime import ops_task_admission as ota

                repair = ota.repair_misclassified_task(task) or {}
                patch.update(repair)
                patch["dev_swarm_retry_requested"] = False
            elif bucket == "needs_device_fabric_lane":
                from inneros_core_runtime import ops_task_admission as ota

                repair = ota.repair_misclassified_task(task) or {}
                if str(repair.get("execution_lane") or "").lower() == "device_fabric" or (
                    ota.looks_like_device_fabric_read(task)
                    and str(task.get("execution_lane") or "").strip().lower()
                    not in ota._AGENTIC_PROTECTED_LANES
                ):
                    patch.update(
                        {
                            "task_class": "operational",
                            "execution_lane": "device_fabric",
                            "runtime_profile": "capability_read",
                            "execution_policy": "read_only",
                            "do_not_auto_dispatch": True,
                            "dev_swarm_retry_requested": False,
                            "status": "queued"
                            if str(task.get("status") or "").lower() in {"waiting_for_binding", "blocked"}
                            else task.get("status"),
                        }
                    )
                    payload = dict(task.get("payload") or {})
                    payload["capability_plane"] = "device_fabric"
                    patch["payload"] = payload
                    patch.update({k: v for k, v in repair.items() if k not in {"payload", "execution_lane"}})
                else:
                    patch.update(repair)
                    patch["dev_swarm_retry_requested"] = False
            if not dry_run:
                db[coordination_live.OPS_TASKS_COL].update_one({"task_id": task_id}, {"$set": patch})
        actions.append(action)
    if not dry_run and actions:
        _save_state({"last_backlog_hygiene_at": now, "last_backlog_hygiene_counts": counts})
    return {"ok": True, "dry_run": dry_run, "reviewed": len(rows), "action_count": len(actions), "counts": counts, "actions": actions[:100]}


def _safe_dev_swarm_requeue_candidate(task: dict[str, Any], *, completed_sibling: bool = False) -> bool:
    """Only retry a locally owned job once and never retry work already delivered."""
    if completed_sibling or task.get("do_not_auto_dispatch") is True:
        return False
    if bool(task.get("review_required")) or _dev_swarm_dispatch_budget_exhausted(task):
        return False
    if str(task.get("owner") or "").lower() != "dev_swarm":
        return False
    if int(task.get("dev_swarm_requeue_count") or 0) >= 1:
        return False
    candidate = {**task, "dev_swarm_retry_requested": True}
    allowed, _reason, _repo = _eligible_reason(candidate)
    return bool(allowed)


def requeue_retryable_blocked_ops(*, limit: int = 80) -> dict[str, Any]:
    """Retry at most once when eligible and no completed correlated owner result exists."""
    db = _db()
    now = _now()
    retry_markers = (
        "product_task_contract_only_not_pass",
        "stale_worker_reclaimed_for_retry",
        "dev_swarm_quality_gate",
        "quality_gate_failed",
    )
    rows = list(
        db[coordination_live.OPS_TASKS_COL]
        .find({"status": "blocked"}, {"_id": 0})
        .sort("updated_at", -1)
        .limit(max(1, min(int(limit or 80), 300)))
    )
    requeued: list[str] = []
    for task in rows:
        task_id = str(task.get("task_id") or "")
        if not task_id or not str(task.get("repo") or "").strip():
            continue
        worker = db[WORKERS_COL].find_one({"task_id": task_id}, {"_id": 0, "blocker": 1, "last_error": 1, "executor": 1}) or {}
        executor = worker.get("executor") if isinstance(worker.get("executor"), dict) else {}
        blob = " ".join(
            [
                str(task.get("dev_swarm_last_skip_reason") or ""),
                str(worker.get("blocker") or ""),
                str(worker.get("last_error") or ""),
                str(executor.get("last_error") or ""),
                str(executor.get("failure_reason") or ""),
            ]
        ).lower()
        evidence = task.get("evidence") if isinstance(task.get("evidence"), dict) else {}
        blob += " " + str(evidence).lower()
        if not any(marker in blob for marker in retry_markers):
            continue
        from inneros_core_runtime import ops_deploy_execution_pause as odep

        if odep.should_skip_dev_swarm_requeue(task, blob):
            continue
        correlation = str(task.get("correlation_id") or "").strip()
        completed_sibling = bool(
            correlation
            and db[coordination_live.OPS_TASKS_COL].find_one(
                {
                    "correlation_id": correlation,
                    "task_id": {"$ne": task_id},
                    "status": "completed",
                },
                {"_id": 1},
            )
        )
        if not _safe_dev_swarm_requeue_candidate(task, completed_sibling=completed_sibling):
            continue
        selector = {"task_id": task_id, "status": "blocked"}
        if task.get("revision") is not None:
            selector["revision"] = task["revision"]
        result = db[coordination_live.OPS_TASKS_COL].update_one(
            selector,
            {
                "$set": {
                    "status": "queued",
                    "dev_swarm_retry_requested": True,
                    "dev_swarm_requeue_at": now,
                    "updated_at": now,
                    "updated_by": "requeue_retryable_blocked_ops",
                },
                "$inc": {"dev_swarm_requeue_count": 1},
            },
        )
        if getattr(result, "modified_count", 0) == 1:
            requeued.append(task_id)
    return {"ok": True, "scanned": len(rows), "requeued": requeued}


def _active_worker_query() -> dict[str, Any]:
    return {
        "status": {"$in": ["starting", "running"]},
        "$or": [
            {"executor.status": {"$exists": False}},
            {"executor.status": {"$nin": list(TERMINAL_EXECUTOR_STATUSES)}},
        ],
    }


def _worker_progress_time(worker: dict[str, Any]) -> datetime | None:
    executor = worker.get("executor") if isinstance(worker.get("executor"), dict) else {}
    candidates = [
        executor.get("last_progress_at"),
        worker.get("started_at"),
        worker.get("created_at"),
    ]
    parsed = [_parse_dt(value) for value in candidates]
    parsed = [value for value in parsed if value]
    return max(parsed) if parsed else None


def _reclaim_stale_workers(db: Any, stale_workers: list[dict[str, Any]], now_iso: str, reason: str) -> dict[str, int]:
    """Reclaim the observed worker generation only, with a cumulative task budget."""
    retriable = 0
    exhausted = 0
    for worker in stale_workers:
        task_id = str(worker.get("task_id") or "")
        if not task_id:
            continue
        task = db[coordination_live.OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
        executor = worker.get("executor") if isinstance(worker.get("executor"), dict) else {}
        reclaim_count = int(executor.get("stale_reclaim_count") or 0) + 1
        try:
            task_reclaims = max(0, int(task.get("dev_swarm_stale_reclaim_count") or 0))
        except (TypeError, ValueError, OverflowError):
            task_reclaims = MAX_STALE_RECLAIMS
        retryable = (
            bool(task)
            and str(task.get("owner") or "").lower() == "dev_swarm"
            and task.get("do_not_auto_dispatch") is not True
            and not _dev_swarm_dispatch_budget_exhausted(task)
            and reclaim_count <= MAX_STALE_RECLAIMS
            and task_reclaims + 1 < MAX_STALE_RECLAIMS
        )
        executor_status = "failed_retryable" if retryable else "blocked"
        blocker = "stale_worker_reclaimed_for_retry" if retryable else "stale_worker_retry_budget_exhausted"

        worker_selector: dict[str, Any] = {
            "task_id": task_id,
            "status": {"$in": ["starting", "running"]},
        }
        for field in ("worker_id", "last_heartbeat_at"):
            if worker.get(field) is not None:
                worker_selector[field] = worker[field]
        if executor.get("last_progress_at") is not None:
            worker_selector["executor.last_progress_at"] = executor["last_progress_at"]
        worker_result = db[WORKERS_COL].update_one(
            worker_selector,
            {
                "$set": {
                    "owner": "dev_swarm",
                    "status": "blocked",
                    "capacity_reconciled_at": now_iso,
                    "capacity_reconcile_reason": reason,
                    "blocker": blocker,
                    "slot_reclaimed_at": now_iso,
                    "executor.status": executor_status,
                    "executor.phase": "stale",
                    "executor.blocker": blocker,
                    "executor.stale_reclaim_count": reclaim_count,
                    "executor.updated_at": now_iso,
                }
            },
        )
        if int(getattr(worker_result, "modified_count", 0) or 0) != 1:
            continue

        task_selector: dict[str, Any] = {
            "task_id": task_id,
            "owner": "dev_swarm",
            "status": {"$in": ["accepted", "in_progress", "running", "worker_starting", "dispatched"]},
        }
        if task.get("dev_swarm_worker_id") is not None and worker.get("worker_id") is not None:
            task_selector["dev_swarm_worker_id"] = worker["worker_id"]
        task_result = db[coordination_live.OPS_TASKS_COL].update_one(
            task_selector,
            {
                "$set": {
                    "status": "blocked",
                    "dev_swarm_last_skip_reason": blocker,
                    "dev_swarm_last_skip_at": now_iso,
                    "dev_swarm_retry_requested": bool(retryable),
                    "updated_at": now_iso,
                },
                "$inc": {"dev_swarm_stale_reclaim_count": 1},
            },
        )
        if int(getattr(task_result, "modified_count", 0) or 0) != 1:
            continue
        _record_watchdog_anomaly_safe(
            {
                "type": blocker,
                "component": "dev_swarm_scheduler",
                "task_id": task_id,
                "repo_actual": worker.get("repo"),
                "worker": worker.get("worker_id") or worker.get("id"),
                "node": worker.get("node"),
                "model": worker.get("model"),
                "profile": worker.get("profile"),
                "severity": "high",
                "evidence": {
                    "reason": reason,
                    "reclaim_count": reclaim_count,
                    "task_reclaims": task_reclaims + 1,
                    "task_attempts": task.get("attempt_count"),
                    "retryable": bool(retryable),
                },
            },
            db=db,
        )
        if retryable:
            retriable += 1
        else:
            exhausted += 1
    return {"retriable": retriable, "exhausted": exhausted}


def _has_recent_task_activity(db: Any, task_id: str, now: datetime) -> bool:
    if not task_id:
        return False
    cutoff = now.timestamp() - STALE_PROGRESS_SECONDS
    worker = db[WORKERS_COL].find_one({"task_id": task_id}, {"_id": 0}) if hasattr(db[WORKERS_COL], "find_one") else None
    if worker and str(worker.get("status") or "").lower() in {"starting", "running", "verification"}:
        progress = _worker_progress_time(worker)
        if progress and progress.timestamp() >= cutoff:
            return True
    task = db[coordination_live.OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) if hasattr(db[coordination_live.OPS_TASKS_COL], "find_one") else None
    if task and str(task.get("status") or "").lower() in {"accepted", "in_progress", "verification", "awaiting_approval"}:
        activity = _task_activity_time(task)
        if activity and activity.timestamp() >= cutoff:
            return True
    return False


def _task_activity_time(task: dict[str, Any]) -> datetime | None:
    """Return the latest non-terminal activity timestamp for an ops task."""
    candidates: list[datetime] = []
    for key in (
        "last_heartbeat_at",
        "last_evidence_at",
        "checkpoint_at",
        "verification_started_at",
        "updated_at",
        "started_at",
    ):
        parsed = _parse_dt(task.get(key))
        if parsed:
            candidates.append(parsed)
    evidence_history = task.get("evidence_history")
    if isinstance(evidence_history, list):
        for item in evidence_history[-5:]:
            if isinstance(item, dict):
                parsed = _parse_dt(item.get("at"))
                if parsed:
                    candidates.append(parsed)
    return max(candidates) if candidates else None


def _expire_inactive_locks(db: Any, now: datetime, now_iso: str) -> dict[str, int]:
    expired = 0
    preserved = 0
    locks = db["ralfia_coordination_locks"].find({"status": "active", "expires_at": {"$lt": now_iso}}, {"_id": 0})
    for lock in locks:
        task_id = str(lock.get("task_id") or "")
        task = db[coordination_live.OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) if task_id else None
        if task and coordination_liveness.is_external_managed_claim(task):
            preserved += 1
            continue
        if _has_recent_task_activity(db, task_id, now):
            preserved += 1
            continue
        result = db["ralfia_coordination_locks"].update_one(
            {"resource_id": lock.get("resource_id"), "status": "active"},
            {"$set": {"status": "expired", "expired_at": now_iso, "updated_at": now_iso, "expired_by": "dev_swarm_reconciler"}},
        )
        expired += int(getattr(result, "modified_count", 0) or 0)
    return {"expired": expired, "preserved_active": preserved}


def _reconcile_stale_ops_tasks(db: Any, now: datetime, now_iso: str, reason: str) -> int:
    """Block active-looking ops tasks that have no live worker and no recent activity."""
    stale_before = now.timestamp() - STALE_OPS_TASK_SECONDS
    statuses = ["accepted", "in_progress", "verification", "awaiting_approval", "running", "worker_starting", "dispatched"]
    reconciled = 0
    rows = db[coordination_live.OPS_TASKS_COL].find({"status": {"$in": statuses}}, {"_id": 0}).limit(200)
    for task in rows:
        task_id = str(task.get("task_id") or "")
        if not task_id:
            continue
        if coordination_liveness.is_external_managed_claim(task):
            continue
        activity = _task_activity_time(task)
        if not activity or activity.timestamp() >= stale_before:
            continue
        if _has_recent_task_activity(db, task_id, now):
            continue
        previous_status = str(task.get("status") or "")
        blocker = "stale_ops_task_timeout"
        result = db[coordination_live.OPS_TASKS_COL].update_one(
            {"task_id": task_id, "status": {"$in": statuses}},
            {
                "$set": {
                    "status": "blocked",
                    "blocker": blocker,
                    "stale_task_timeout_at": now_iso,
                    "stale_previous_status": previous_status,
                    "dev_swarm_retry_requested": False,
                    "dev_swarm_last_skip_reason": blocker,
                    "dev_swarm_last_skip_at": now_iso,
                    "updated_at": now_iso,
                    "updated_by": "dev_swarm_reconciler",
                },
                "$push": {
                    "state_history": {
                        "from": previous_status,
                        "to": "blocked",
                        "actor": "dev_swarm_reconciler",
                        "at": now_iso,
                        "reason": blocker,
                        "reconcile_reason": reason,
                    }
                },
            },
        )
        changed = int(getattr(result, "modified_count", 0) or 0)
        reconciled += changed
        if changed:
            try:
                from inneros_core_runtime import ops_lifecycle

                ops_lifecycle.emit_owner_terminal_whatsapp(
                    {**task, "status": "blocked", "blocker": blocker},
                    previous_status=previous_status,
                )
            except Exception:
                pass
            _publish_dev_swarm_event(
                "task.blocked",
                task=task,
                task_id=task_id,
                repo=str(task.get("repo") or task.get("related_project") or ""),
                status="blocked",
                payload={"reason": blocker, "previous_status": previous_status, "reconcile_reason": reason},
            )
    return reconciled


def reconcile_capacity_state(reason: str = "scheduler_tick") -> dict[str, Any]:
    db = _db()
    now = datetime.now(timezone.utc)
    try:
        from inneros_core_runtime import coordination_liveness
        liveness_rec = coordination_liveness.reconcile_coordination_liveness(now=now, dry_run=False)
    except Exception as exc:
        liveness_rec = {"ok": False, "error": str(exc)}
    now_iso = now.isoformat()
    stale_before = now.timestamp() - STALE_WORKER_SECONDS
    stale_progress_before = now.timestamp() - STALE_PROGRESS_SECONDS
    executed_res = db[WORKERS_COL].update_many(
        {"status": {"$in": ["starting", "running", "verification"]}, "executor.status": "executed"},
        {"$set": {"status": "executed", "capacity_reconciled_at": now_iso, "capacity_reconcile_reason": reason}},
    )
    failed_res = db[WORKERS_COL].update_many(
        {"status": {"$in": ["starting", "running", "verification"]}, "executor.status": {"$in": ["failed", "needs_implementation"]}},
        {"$set": {"status": "blocked", "capacity_reconciled_at": now_iso, "capacity_reconcile_reason": reason}},
    )
    blocked_res = db[WORKERS_COL].update_many(
        {"status": {"$in": ["starting", "running", "verification"]}, "executor.status": "blocked"},
        {"$set": {"status": "blocked", "capacity_reconciled_at": now_iso, "capacity_reconcile_reason": reason}},
    )
    terminal_modified = executed_res.modified_count + failed_res.modified_count + blocked_res.modified_count

    invalid_route_count = 0
    for worker in db[WORKERS_COL].find(
        {
            "status": {"$in": ["starting", "running"]},
            "$or": [{"executor.status": {"$exists": False}}, {"executor.status": {"$nin": list(TERMINAL_EXECUTOR_STATUSES)}}],
        },
        {"_id": 0},
    ):
        task_id = str(worker.get("task_id") or "")
        task = _task_doc(task_id) if task_id else None
        if not task:
            invalid_reason = "task_not_found"
            expected_repo = None
        else:
            ok, invalid_reason, expected_repo = _eligible_reason(task)
            worker_repo = _worker_repo(worker)
            ops_status = str(task.get("status") or "").lower()
            if ops_status in OPS_TERMINAL_STATUSES and not _ops_auto_retry_allowed(task):
                invalid_reason = f"ops_status_{ops_status}_no_auto_retry"
                ok = False
            if ok:
                continue
            # An actively running worker may have incremented attempt_count to the
            # dispatch budget cap or transitioned the ops_task to in_progress as
            # part of its own in-flight run. Never invalidate/block an active
            # worker for those non-routing reasons while it is still executing.
            if (
                str(worker.get("status") or "").lower() in {"starting", "running"}
                and ops_status not in OPS_TERMINAL_STATUSES
                and invalid_reason in _IN_FLIGHT_NON_INVALID_REASONS
            ):
                continue
            if invalid_reason == "repo_not_inferred" and worker_repo:
                policy = local_execution_plane.repo_policy_status(worker_repo)
                if policy.get("ok") and policy.get("write_scope") not in {"none", "read_only"}:
                    db[WORKERS_COL].update_one({"task_id": task_id}, {"$set": {"repo": worker_repo, "executor.expected_repo": worker_repo, "updated_at": now_iso}})
                    continue
                expected_repo = worker_repo
        blocker = f"invalid_dev_swarm_route:{invalid_reason}"
        db[WORKERS_COL].update_one(
            {"task_id": task_id},
            {
                "$set": {
                    "status": "blocked",
                    "capacity_reconciled_at": now_iso,
                    "capacity_reconcile_reason": reason,
                    "blocker": blocker,
                    "slot_reclaimed_at": now_iso,
                    "executor.status": "blocked",
                    "executor.phase": "invalid_route",
                    "executor.blocker": blocker,
                    "executor.expected_repo": expected_repo,
                    "executor.updated_at": now_iso,
                }
            },
        )
        if task_id:
            db[coordination_live.OPS_TASKS_COL].update_one(
                {"task_id": task_id},
                {
                    "$set": {
                        "owner": "dev_swarm",
                        "status": "blocked",
                        "dev_swarm_last_skip_reason": blocker,
                        "dev_swarm_last_skip_at": now_iso,
                        "dev_swarm_retry_requested": False,
                        "updated_at": now_iso,
                    }
                },
            )
        _record_watchdog_anomaly_safe(
            {
                "type": blocker,
                "component": "dev_swarm_scheduler",
                "task_id": task_id,
                "repo_expected": expected_repo,
                "repo_actual": worker.get("repo"),
                "worker": worker.get("worker_id") or worker.get("id"),
                "node": worker.get("node"),
                "model": worker.get("model"),
                "profile": worker.get("profile"),
                "severity": "high",
                "evidence": {"reason": invalid_reason, "reconcile_reason": reason},
            }
        , db=db)
        invalid_route_count += 1

    stale_workers = []
    for worker in db[WORKERS_COL].find(
        {
            "status": {"$in": ["starting", "running"]},
            "$or": [{"executor.status": {"$exists": False}}, {"executor.status": {"$nin": list(TERMINAL_EXECUTOR_STATUSES)}}],
        },
        {"_id": 0},
    ):
        heartbeat = _parse_dt(worker.get("last_heartbeat_at") or worker.get("updated_at"))
        progress = _worker_progress_time(worker)
        heartbeat_expired = bool(heartbeat and heartbeat.timestamp() < stale_before)
        progress_expired = bool(progress and progress.timestamp() < stale_progress_before)
        if heartbeat_expired or progress_expired:
            stale_workers.append(worker)
    stale_reclaim = _reclaim_stale_workers(db, stale_workers, now_iso, reason) if stale_workers else {"retriable": 0, "exhausted": 0}
    lock_res = _expire_inactive_locks(db, now, now_iso)
    stale_ops_reconciled = _reconcile_stale_ops_tasks(db, now, now_iso, reason)
    dispatch_rec = dev_swarm_dispatch_reconcile.reconcile_launch_dispatch_gaps(
        db,
        now=now,
        now_iso=now_iso,
        reason=reason,
        workers_col=WORKERS_COL,
        publish_event=_publish_dev_swarm_event,
    )
    active = db[WORKERS_COL].count_documents(_active_worker_query())
    return {
        "ok": True,
        "reason": reason,
        "terminal_workers_reconciled": terminal_modified,
        "invalid_route_workers_reconciled": invalid_route_count,
        "stale_workers_reconciled": stale_reclaim["retriable"] + stale_reclaim["exhausted"],
        "stale_workers_retryable": stale_reclaim["retriable"],
        "stale_workers_exhausted": stale_reclaim["exhausted"],
        "stale_ops_tasks_reconciled": stale_ops_reconciled,
        "launch_dispatch_reconcile": dispatch_rec,
        "expired_locks": lock_res["expired"],
        "preserved_active_locks": lock_res["preserved_active"],
        "active_worker_count": active,
    }


def _ops_auto_retry_allowed(task: dict[str, Any]) -> bool:
    """Only explicit retry flag may relaunch blocked/in_progress ops owned by dev_swarm."""
    if not task.get("dev_swarm_retry_requested"):
        return False
    owner = str(task.get("owner") or "").lower()
    assignee = str(task.get("assignee") or "").lower()
    return owner == "dev_swarm" or assignee == "dev_swarm" or dev_swarm_dispatch_reconcile.is_dev_swarm_managed_task(task)


def _contributor_repo_gate(task: dict[str, Any]) -> tuple[bool, str | None, str | None]:
    """Protect externally-targeted GitLab MRs from a contaminated InnerOS binding.

    Project 'gitlab' is an umbrella label, not an executable repository.  Only
    apply this narrow rule when an actual upstream GitLab MR URL/reference is
    present.  Unrelated InnerOS connector-development tasks are unaffected.
    """
    if str(task.get("project_id") or "").strip().lower() != "gitlab":
        return True, None, None
    text = _task_search_text(task) + " " + str(task.get("objective") or "").lower()
    external_mr = bool(
        re.search(r"gitlab-org/gitlab/-/merge_requests/[0-9]+", text)
        or re.search(r"gitlab-org/gitlab\s*![0-9]+", text)
    )
    if not external_mr:
        return True, None, None
    expected = "rafagye/gitlab"
    current = _structured_repo_binding(task) or _repo_from_related_project(task)
    if not current:
        return False, "external_mr_requires_explicit_repo_binding", expected
    if current.lower() != expected.lower():
        return False, "external_mr_repo_binding_mismatch", expected
    return True, None, expected


def _eligible_reason(task: dict[str, Any]) -> tuple[bool, str, str | None]:
    task = normalize_producer_task(task)
    gate_ok, gate_reason, gate_repo = _contributor_repo_gate(task)
    if not gate_ok:
        return False, str(gate_reason), gate_repo
    # Explicit human/IDE handoffs are never eligible for unattended re-dispatch,
    # even if older coordination projections retain owner=dev_swarm.
    if task.get("do_not_auto_dispatch") is True:
        return False, "do_not_auto_dispatch", gate_repo
    if dev_swarm_dispatch_reconcile.is_dev_swarm_managed_task(task) and _dev_swarm_dispatch_budget_exhausted(task):
        return False, "dev_swarm_dispatch_budget_exhausted", gate_repo
    status = str(task.get("status") or "").lower()
    cooldown = _parse_dt(task.get("cooldown_until"))
    if cooldown and cooldown > datetime.now(timezone.utc):
        return False, "coordination_liveness_cooldown_active", None
    retry_allowed = status == "blocked" and _ops_auto_retry_allowed(task)
    dispatch_retry = (
        task.get("dev_swarm_retry_requested")
        # Requeue hygiene parks retryable internal work in queued. Without this
        # status the scheduler silently ignores the request forever.
        and status in (dev_swarm_dispatch_reconcile.DISPATCH_PENDING_STATUSES | {"queued"})
        and dev_swarm_dispatch_reconcile.is_dev_swarm_managed_task(task)
    )
    if status in OPS_TERMINAL_STATUSES and not retry_allowed and not dispatch_retry:
        return False, "status_not_proposed", None
    if (
        status not in ELIGIBLE_STATUSES
        and not retry_allowed
        and not dispatch_retry
        and not (
            status in {"accepted", "in_progress", "running", "worker_starting", "dispatched"}
            and str(task.get("owner") or "").lower() == "dev_swarm"
        )
    ):
        return False, "status_not_proposed", None
    assignee = str(task.get("assignee") or "").lower()
    if assignee not in ALLOWED_ASSIGNEES:
        return False, f"assignee_not_swarm_eligible:{assignee}", None
    text = _task_search_text(task)
    if _is_non_dev_ops_task(task, text):
        return False, "non_development_ops_filtered", None

    lane = _execution_lane_for_task(task)
    binding_repo = _structured_repo_binding(task) or _repo_from_related_project(task)
    inferred_repo = _infer_repo(task)
    repo = binding_repo or inferred_repo

    product_binding_markers = (
        "inneros-alpha-alpaca",
        "inneros-webmcp",
        "innerspark-workforce-ai",
        "workforce",
        "femar",
        "xprize",
        "devpost",
        "cloudflare",
    )
    if _requires_structured_binding(task, text) and not binding_repo:
        platform_context = any(marker in text for marker in ("innerops", "all things agentic", "agentic platform"))
        product_context = any(marker in text for marker in product_binding_markers)
        if product_context and not (repo == SAFE_INNEROS_REPO and platform_context):
            return False, "blocked_missing_task_binding", None
        if not (repo == SAFE_INNEROS_REPO and platform_context) and not (lane == LOCAL_DEV_SWARM_LANE and repo == SAFE_INNEROS_REPO):
            return False, "blocked_missing_task_binding", None
    if lane and lane != LOCAL_DEV_SWARM_LANE:
        return False, f"execution_lane_not_local_dev_swarm:{lane}", None
    if assignee in {"codex", "cursor", "antigravity"} and not retry_allowed and lane != LOCAL_DEV_SWARM_LANE:
        return False, "execution_lane_required_for_dev_swarm", None
    if not repo:
        return False, "blocked_missing_task_binding", None
    dep_id = _task_dependency_id(task)
    if dep_id and not _task_dependency_satisfied(dep_id):
        return False, f"waiting_on_dependency:{dep_id}", repo
    policy = local_execution_plane.repo_policy_status(repo)
    if not policy.get("ok"):
        return False, f"repo_policy_denied:{policy.get('error')}", repo
    if policy.get("write_scope") in {"none", "read_only"}:
        return False, "repo_read_only_policy", repo
    return True, "eligible", repo


def scheduler_status() -> dict[str, Any]:
    db = _db()
    reconcile = reconcile_capacity_state(reason="scheduler_status")
    state = _state()
    capacity = capacity_status()
    active_statuses = ["accepted", "in_progress", "blocked", "awaiting_approval", "verification"]
    workers = list(db[WORKERS_COL].find({}, {"_id": 0}).sort("updated_at", -1).limit(20))
    for worker in workers:
        launch = worker.get("launch") if isinstance(worker.get("launch"), dict) else {}
        plan = launch.get("plan") if isinstance(launch.get("plan"), dict) else {}
        # Compute a presentation-only label. Never rewrite historical ops task IDs
        # or alter durable task titles during a read-only scheduler status query.
        worker["display_title"] = local_execution_plane.human_dev_swarm_title(
            str(worker.get("repo") or ""),
            str(plan.get("objective") or ""),
        )
    return {
        "ok": True,
        "executor_version": EXECUTOR_VERSION,
        "state": state,
        "reconcile": reconcile,
        "capacity": capacity,
        "active_worker_count": db[WORKERS_COL].count_documents(_active_worker_query()),
        "proposed_count": db[coordination_live.OPS_TASKS_COL].count_documents({"status": "proposed"}),
        "active_ops_count": db[coordination_live.OPS_TASKS_COL].count_documents({"status": {"$in": active_statuses}}),
        "recent_workers": workers,
    }


def executor_status() -> dict[str, Any]:
    db = _db()
    reconcile = reconcile_capacity_state(reason="executor_status")
    capacity = capacity_status()
    running = list(db[WORKERS_COL].find(_active_worker_query(), {"_id": 0}).sort("updated_at", -1).limit(20))
    executed = db[WORKERS_COL].count_documents({"executor.status": {"$in": ["executed", "needs_implementation"]}})
    failed = db[WORKERS_COL].count_documents({"executor.status": "failed"})
    return {
        "ok": True,
        "executor_version": EXECUTOR_VERSION,
        "reconcile": reconcile,
        "capacity": capacity,
        "running_count": len(running),
        "executed_count": executed,
        "failed_count": failed,
        "recent_running": [
            {
                "task_id": w.get("task_id"),
                "branch": w.get("branch"),
                "repo": w.get("repo"),
                "node": w.get("node"),
                "worktree": _worker_worktree(w),
                "phase": (w.get("executor") or {}).get("phase"),
                "attempts": (w.get("executor") or {}).get("attempt_count", 0),
                "files_touched": (w.get("executor") or {}).get("files_touched", []),
                "test_status": (w.get("executor") or {}).get("test_status"),
                "commit": (w.get("executor") or {}).get("commit"),
                "blocker": (w.get("executor") or {}).get("blocker"),
                "executor": w.get("executor"),
            }
            for w in running
        ],
    }


def _command_succeeded(item: dict[str, Any]) -> bool:
    result = item.get("result") or {}
    command_result = result.get("command_result")
    if isinstance(command_result, dict):
        return bool(result.get("ok")) and bool(command_result.get("ok"))
    return bool(result.get("ok"))


def _test_command_for_worktree(worktree: Path) -> list[str] | None:
    if (worktree / "package.json").exists():
        return ["npm", "run", "lint"]
    if (worktree / "pyproject.toml").exists() or (worktree / "requirements.txt").exists():
        return ["python3", "-m", "compileall", "."]
    return None


def _implementation_writes_for_objective(objective: str) -> list[dict[str, str]]:
    """Return deterministic safe writes for explicit smoke-test objectives.

    This keeps the generic executor from being report-only while still avoiding
    free-form edits. Broader feature work must come through specialized agents.
    """
    lowered = objective.lower()
    if "src/inneros/runtime_health.py" in lowered and "tests/test_runtime_health.py" in lowered:
        module_content = '''"""Deterministic runtime-health contract for InnerOS local execution."""

from __future__ import annotations


def runtime_health_status() -> dict[str, str | bool]:
    """Return a tiny stable payload used by dev-swarm E2E tests."""
    return {
        "ok": True,
        "component": "runtime_health",
        "runtime": "local-dev-swarm",
    }
'''
        test_content = '''import unittest

from src.inneros.runtime_health import runtime_health_status


class RuntimeHealthTests(unittest.TestCase):
    def test_runtime_health_status(self):
        status = runtime_health_status()
        self.assertTrue(status["ok"])
        self.assertEqual(status["component"], "runtime_health")
        self.assertEqual(status["runtime"], "local-dev-swarm")


if __name__ == "__main__":
    unittest.main()
'''
        return [
            {"path": "src/inneros/runtime_health.py", "content": module_content},
            {"path": "tests/test_runtime_health.py", "content": test_content},
        ]
    if "src/modules/controlplane_smoke.py" not in lowered or "tests/test_controlplane_smoke.py" not in lowered:
        return []
    module_content = '''"""Deterministic control-plane smoke contract for InnerOS local execution."""

from __future__ import annotations


def controlplane_smoke_status() -> dict[str, str | bool]:
    """Return a tiny stable payload used by dev-swarm E2E tests."""
    return {
        "ok": True,
        "component": "controlplane_smoke",
        "runtime": "local-dev-swarm",
    }
'''
    test_content = '''import unittest

from src.modules.controlplane_smoke import controlplane_smoke_status


class ControlplaneSmokeTests(unittest.TestCase):
    def test_controlplane_smoke_status(self):
        status = controlplane_smoke_status()
        self.assertTrue(status["ok"])
        self.assertEqual(status["component"], "controlplane_smoke")
        self.assertEqual(status["runtime"], "local-dev-swarm")


if __name__ == "__main__":
    unittest.main()
'''
    return [
        {"path": "src/modules/controlplane_smoke.py", "content": module_content},
        {"path": "tests/test_controlplane_smoke.py", "content": test_content},
    ]


def _cleanup_generated_python_artifacts(worktree: Path) -> list[str]:
    removed: list[str] = []
    for root_name in ("src", "tests"):
        root = worktree / root_name
        if not root.exists():
            continue
        for pyc in root.rglob("*.pyc"):
            try:
                pyc.unlink()
                removed.append(str(pyc.relative_to(worktree)))
            except OSError:
                pass
        for cache_dir in sorted(root.rglob("__pycache__"), key=lambda p: len(p.parts), reverse=True):
            try:
                cache_dir.rmdir()
                removed.append(str(cache_dir.relative_to(worktree)))
            except OSError:
                pass
    return removed


def scheduler_start(max_concurrent: int = DEFAULT_MAX_CONCURRENT, dry_run: bool = False) -> dict[str, Any]:
    max_c = max(DEFAULT_MAX_CONCURRENT, min(int(max_concurrent or DEFAULT_MAX_CONCURRENT), 12))
    if dry_run:
        return {"ok": True, "dry_run": True, "would_set": {"enabled": True, "max_concurrent": max_c}}
    state = _save_state({"enabled": True, "max_concurrent": max_c, "started_at": _now(), "stopped_at": None, "stop_reason": ""})
    coordination_live.bump_revision(reason="dev_swarm_scheduler enabled", source="dev_swarm")
    return {"ok": True, "state": state}


def scheduler_stop(reason: str = "", dry_run: bool = False) -> dict[str, Any]:
    if dry_run:
        return {"ok": True, "dry_run": True, "would_set": {"enabled": False, "reason": reason}}
    state = _save_state({"enabled": False, "stopped_at": _now(), "stop_reason": reason[:300]})
    coordination_live.bump_revision(reason="dev_swarm_scheduler stopped", source="dev_swarm")
    return {"ok": True, "state": state}


def scheduler_tick(limit: int = 6, dry_run: bool = False, include_fixtures: bool = False) -> dict[str, Any]:
    db = _db()
    reconcile = reconcile_capacity_state(reason="scheduler_tick")
    state = _state()
    capacity = capacity_status()
    recommended = int((capacity.get("recommendation") or {}).get("recommended_concurrency_total") or DEFAULT_MAX_CONCURRENT)
    configured = int(state.get("max_concurrent") or DEFAULT_MAX_CONCURRENT)
    # Older persisted state sometimes pinned the swarm to 1/2 even when the
    # capacity governor admitted four lanes. Treat DEFAULT_MAX_CONCURRENT as
    # the floor for normal operation and let the governor remain the ceiling.
    effective_configured = max(DEFAULT_MAX_CONCURRENT, configured)
    max_concurrent = max(1, min(effective_configured, recommended or DEFAULT_MAX_CONCURRENT, 12))
    active = db[WORKERS_COL].count_documents(_active_worker_query())
    available = max(0, max_concurrent - active)
    if not state.get("enabled") and not dry_run:
        return {"ok": True, "enabled": False, "started": [], "skipped": [], "capacity": capacity, "available": available, "reconcile": reconcile}
    query: dict[str, Any] = {"status": "proposed"}
    if include_fixtures:
        query = {
            "status": "proposed",
            "$or": [
                {"tags": "dev_swarm_fixture"},
                {"task_id": {"$in": list(LEGACY_SAFE_TASK_IDS)}},
            ],
        }
    scan_limit = max(max(1, min(limit, 25)) * 5, 50)
    tasks = _load_scheduler_candidates(db, query, scan_limit)
    retry_query: dict[str, Any]
    if include_fixtures:
        retry_query = {
            "status": "blocked",
            "$or": [
                {"task_id": {"$in": list(LEGACY_SAFE_TASK_IDS)}},
                {"tags": "dev_swarm_fixture"},
            ],
        }
    else:
        retry_query = {
            "status": "blocked",
            "$or": [
                {"task_id": {"$in": list(LEGACY_SAFE_TASK_IDS)}},
                {"owner": "dev_swarm"},
            ],
        }
    retry_ids = [
        row["task_id"]
        for row in db[WORKERS_COL]
        .find(retry_query, {"_id": 0, "task_id": 1})
        .limit(max(1, min(limit, 25)))
        if row.get("task_id")
    ]
    if not include_fixtures:
        ops_retry_ids = [
            row["task_id"]
            for row in db[coordination_live.OPS_TASKS_COL]
            .find(
                {
                    "dev_swarm_retry_requested": True,
                    "$or": [
                        {"owner": "dev_swarm"},
                        {"assignee": "dev_swarm"},
                        {"execution_lane": "local_dev_swarm"},
                    ],
                    "status": {
                        "$in": [
                            "accepted",
                            "in_progress",
                            "blocked",
                            "running",
                            "worker_starting",
                            "dispatched",
                            "proposed",
                            "queued",  # only fetched when dev_swarm_retry_requested is true
                        ]
                    },
                },
                {"_id": 0, "task_id": 1},
            )
            .limit(max(1, min(limit, 25)))
            if row.get("task_id")
        ]
        retry_ids.extend(tid for tid in ops_retry_ids if tid not in retry_ids)
    # Only retry when ops explicitly requests it; blocked workers alone must not relaunch.
    if retry_ids:
        retry_ids = [
            tid
            for tid in retry_ids
            if (doc := db[coordination_live.OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0, "dev_swarm_retry_requested": 1, "status": 1}))
            and doc.get("dev_swarm_retry_requested")
            and str(doc.get("status") or "").lower()
            in {"accepted", "in_progress", "blocked", "running", "worker_starting", "dispatched", "proposed", "queued"}
        ]
    if retry_ids:
        seen = {task.get("task_id") for task in tasks}
        retry_tasks = db[coordination_live.OPS_TASKS_COL].find(
            {
                "task_id": {"$in": retry_ids},
                "dev_swarm_retry_requested": True,
                "status": {"$in": ["accepted", "in_progress", "blocked", "running", "worker_starting", "dispatched", "proposed", "queued"]},
            },
            {"_id": 0},
        )
        tasks.extend(task for task in retry_tasks if task.get("task_id") not in seen)
    tasks.sort(key=_priority_key)
    selected: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    filtered: list[dict[str, Any]] = []
    for task in tasks:
        bucket = str(task.get("coordination_bucket") or task.get("cleanup_bucket") or "").strip()
        if bucket in {
            "email_ops_backlog",
            "needs_repo_metadata",
            "closed_watchdog_noise",
            "cancelled_stale_duplicate_shadow",
            "ready_for_integration_guardian",
            "needs_execution_lane",
        }:
            filtered.append({"task_id": task.get("task_id"), "reason": bucket})
            continue
        text = _task_search_text(task)
        if _is_non_dev_ops_task(task, text):
            reason = "non_development_ops_filtered"
            filtered.append({"task_id": task.get("task_id"), "reason": reason})
            if not dry_run:
                _publish_dev_swarm_event(
                    "scheduler.skipped",
                    task=task,
                    task_id=str(task.get("task_id") or ""),
                    status="skipped",
                    payload={"reason": reason, "queue": "development"},
                )
                db[coordination_live.OPS_TASKS_COL].update_one(
                    {"task_id": task.get("task_id")},
                    {"$set": {"dev_swarm_last_skip_reason": reason, "dev_swarm_last_skip_at": _now(), "dev_swarm_last_skip_repo": None}},
                )
            continue
        if len(selected) >= available and not dry_run:
            skipped.append({"task_id": task.get("task_id"), "reason": "capacity_full"})
            continue
        ok, reason, repo = _eligible_reason(task)
        if not ok:
            skipped.append({"task_id": task.get("task_id"), "reason": reason, "repo": repo})
            if not dry_run:
                _publish_dev_swarm_event(
                    "scheduler.skipped",
                    task=task,
                    task_id=str(task.get("task_id") or ""),
                    repo=str(repo or ""),
                    status="skipped",
                    payload={"reason": reason, "queue": "development"},
                )
                db[coordination_live.OPS_TASKS_COL].update_one(
                    {"task_id": task.get("task_id")},
                    {"$set": {"dev_swarm_last_skip_reason": reason, "dev_swarm_last_skip_at": _now(), "dev_swarm_last_skip_repo": repo}},
                )
            continue
        task_id = str(task.get("task_id"))
        preferred = str(task.get("preferred_provider") or (task.get("payload") or {}).get("preferred_provider") or "local-intel-4")
        selected.append({"task_id": task_id, "repo": repo, "priority": task.get("priority"), "preferred_provider": preferred})
        if not dry_run:
            _publish_dev_swarm_event(
                "scheduler.selected",
                task=task,
                task_id=task_id,
                repo=str(repo or ""),
                status="selected",
                payload={
                    "priority": task.get("priority"),
                    "available_before_selection": available,
                    "selected_index": len(selected) - 1,
                },
            )
        if dry_run:
            continue
    if dry_run:
        return {"ok": True, "dry_run": True, "enabled": bool(state.get("enabled")), "selected": selected, "skipped": skipped, "filtered": filtered, "filtered_count": len(filtered), "capacity": capacity, "available": available, "reconcile": reconcile, "admission_policy": "repo_policy_priority_capacity"}

    batches: dict[str, list[str]] = {}
    for row in selected:
        batches.setdefault(str(row.get("repo") or SAFE_INNEROS_REPO), []).append(str(row["task_id"]))
    results: list[dict[str, Any]] = []
    for repo, ids in batches.items():
        results.append(fanout_execute(repo=repo, task_ids=ids, concurrency=min(max_concurrent, len(ids)), dry_run=False))
    _save_state({"last_tick_at": _now(), "last_tick_started": len(selected), "last_tick_skipped": len(skipped), "last_tick_core": "fanout_execute"})
    return {
        "ok": all(result.get("ok") for result in results) if results else True,
        "enabled": bool(state.get("enabled")),
        "capacity": capacity,
        "available": available,
        "active_worker_count": active,
        "reconcile": reconcile,
        "selected": selected,
        "skipped": skipped,
        "filtered": filtered,
        "filtered_count": len(filtered),
        "results": results,
        "admission_policy": "repo_policy_priority_capacity",
    }


def _load_scheduler_candidates(db: Any, base_query: dict[str, Any], scan_limit: int) -> list[dict[str, Any]]:
    """Load proposed tasks without letting Mongo natural order hide new P0s."""
    priorities = ["critical", "p0", "p1", "normal", "p2", "low"]
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()

    def is_latest(row: dict[str, Any]) -> bool:
        task_id = str(row.get("task_id") or "")
        if not task_id:
            return False
        latest = (
            db[coordination_live.OPS_TASKS_COL]
            .find({"task_id": task_id}, {"_id": 0, "task_id": 1, "status": 1, "updated_at": 1, "created_at": 1, "revision": 1})
            .sort([("updated_at", -1), ("created_at", -1), ("revision", -1)])
            .limit(1)
        )
        latest_row = next(iter(latest), None)
        if not latest_row:
            return True
        return (
            str(latest_row.get("status") or "") == str(row.get("status") or "")
            and str(latest_row.get("updated_at") or "") == str(row.get("updated_at") or "")
            and int(latest_row.get("revision") or row.get("revision") or 1) == int(row.get("revision") or latest_row.get("revision") or 1)
        )

    per_bucket = max(5, min(scan_limit, 100))
    for priority in priorities:
        query = {**base_query, "priority": priority}
        rows = db[coordination_live.OPS_TASKS_COL].find(query, {"_id": 0}).sort("created_at", -1).limit(per_bucket)
        for row in rows:
            task_id = str(row.get("task_id") or "")
            if task_id and task_id not in seen and is_latest(row):
                seen.add(task_id)
                selected.append(row)
    if len(selected) < scan_limit:
        rows = db[coordination_live.OPS_TASKS_COL].find(base_query, {"_id": 0}).sort("created_at", -1).limit(scan_limit)
        for row in rows:
            task_id = str(row.get("task_id") or "")
            if task_id and task_id not in seen and is_latest(row):
                seen.add(task_id)
                selected.append(row)
    return selected


def _executor_report_markdown(
    *,
    worker: dict[str, Any],
    task: dict[str, Any] | None,
    commands: list[dict[str, Any]],
    local_model: dict[str, Any],
    outcome: str,
) -> str:
    title = (task or {}).get("title") or worker.get("task_id")
    objective = _worker_objective(worker, task)
    lines = [
        f"# Dev Swarm Executor Report — {worker.get('task_id')}",
        "",
        f"- Task: `{worker.get('task_id')}`",
        f"- Title: {title}",
        f"- Repo: `{worker.get('repo')}`",
        f"- Branch: `{worker.get('branch')}`",
        f"- Worktree: `{_worker_worktree(worker) or 'missing'}`",
        f"- Outcome: `{outcome}`",
        f"- Generated: `{_now()}`",
        "",
        "## Objective",
        "",
        objective[:4000] or "_No objective found._",
        "",
        "## Checks",
        "",
    ]
    for item in commands:
        cmd = " ".join(item.get("command") or [])
        result = item.get("result") or {}
        command_result = result.get("command_result") or result
        lines.extend(
            [
                f"### `{cmd}`",
                "",
                f"- ok: `{bool(result.get('ok'))}`",
                f"- returncode: `{command_result.get('returncode', 'n/a')}`",
                "",
                "```text",
                str(command_result.get("stdout") or command_result.get("stderr") or "")[:6000],
                "```",
                "",
            ]
        )
    lines.extend(["## Local Model Plan", ""])
    if local_model.get("ok"):
        response = local_model.get("response") or local_model.get("text") or local_model.get("content") or ""
        lines.extend([str(response)[:8000], ""])
    else:
        lines.extend([f"Local model unavailable or declined: `{local_model.get('error') or local_model.get('reason')}`", ""])
    lines.extend(
        [
            "## Executor Boundary",
            "",
            "This executor ran allowlisted diagnostics, generated a local plan, wrote evidence, and committed it on the isolated branch. Product code changes still require a specialized implementation agent unless the generated patch is explicitly approved and applied through Local Execution Plane.",
            "",
        ]
    )
    return "\n".join(lines)


_DEV_SWARM_TASK_EXECUTABLE = frozenset({"proposed", "claimed", "accepted", "in_progress", "running"})
_DEV_SWARM_TASK_TERMINAL = frozenset(
    {"completed", "failed", "blocked", "partial", "cancelled", "superseded", "awaiting_owner_authorization"}
)


def _executor_worker_needs_tick(worker: dict[str, Any]) -> bool:
    executor = worker.get("executor") or {}
    status = str(executor.get("status") or "")
    phase = str(executor.get("phase") or "")
    if status in {"", "pending", "failed_retryable"}:
        return True
    if status == "running" and phase in {"queued", "launch_pending_worker", "hydrating"}:
        return True
    if status == "running" and phase in {"inference", "apply", "test"}:
        from datetime import datetime, timezone

        def _parse(raw: Any) -> datetime | None:
            if not raw:
                return None
            try:
                dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            except Exception:
                return None

        now = datetime.now(timezone.utc)
        for key in ("last_progress_at", "updated_at", "last_heartbeat_at"):
            ts = _parse(executor.get(key) if key != "last_heartbeat_at" else worker.get(key))
            if ts and (now - ts).total_seconds() > 120:
                return True
        return False
    return False


def _archive_dev_swarm_worker(db: Any, task_id: str, *, reason: str) -> None:
    if not task_id:
        return
    db[WORKERS_COL].update_one(
        {"task_id": task_id, "status": {"$in": ["running", "blocked", "starting"]}},
        {
            "$set": {
                "status": "archived",
                "executor.status": "failed",
                "executor.phase": "terminal_task",
                "updated_at": _now(),
                "archive_reason": reason,
            }
        },
    )


def _executor_pick_workers(db: Any, limit: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Prefer runnable local work; skip stale workers bound to terminal/missing ops tasks."""
    cap = max(1, min(int(limit or 2), 6))
    pool = list(
        db[WORKERS_COL]
        .find(
            {
                "status": {"$in": ["running", "blocked"]},
                "task_id": {"$regex": r"^ops_"},
                "$or": [
                    {"executor.status": {"$exists": False}},
                    {"executor.status": {"$in": ["", "pending", "failed_retryable"]}},
                    {"executor.status": "running", "executor.phase": "queued"},
                    {
                        "executor.status": "running",
                        "executor.phase": {
                            "$in": ["launch_pending_worker", "hydrating", "inference", "apply", "test"]
                        },
                    },
                ],
            },
            {"_id": 0},
        )
        .sort("updated_at", -1)
        .limit(max(cap * 20, 40))
    )
    skipped: list[dict[str, Any]] = []
    candidates: list[tuple[int, str, dict[str, Any]]] = []
    for worker in pool:
        if not _executor_worker_needs_tick(worker):
            continue
        task_id = str(worker.get("task_id") or "")
        repo = str(worker.get("repo") or "")
        branch = str(worker.get("branch") or "")
        if not task_id or not repo or not branch:
            skipped.append({"task_id": task_id, "reason": "worker_missing_metadata"})
            continue
        task = _task_doc(task_id) or {}
        status = str(task.get("status") or "").lower()
        if not task:
            skipped.append({"task_id": task_id, "reason": "ops_task_missing"})
            _archive_dev_swarm_worker(db, task_id, reason="ops_task_missing")
            continue
        if status in _DEV_SWARM_TASK_TERMINAL or status not in _DEV_SWARM_TASK_EXECUTABLE:
            skipped.append({"task_id": task_id, "reason": f"task_not_executable:{status or 'unknown'}"})
            _archive_dev_swarm_worker(db, task_id, reason=f"task_terminal:{status}")
            continue
        if task.get("execution_stop") or task.get("superseded_by"):
            skipped.append({"task_id": task_id, "reason": "task_stopped_or_superseded"})
            _archive_dev_swarm_worker(db, task_id, reason="task_stopped")
            continue
        priority = 0
        tags = set(task.get("tags") or [])
        if "local_dev_swarm" in tags or task.get("preferred_provider") in {"local-dev-swarm", "dev_swarm", "local-amd-5"}:
            priority += 100
        if str(task.get("priority") or "").lower() in {"p0", "p1"}:
            priority += 50
        if status in {"in_progress", "accepted", "claimed"}:
            priority += 10
        candidates.append((priority, str(task.get("updated_at") or ""), worker))
    candidates.sort(key=lambda row: (-row[0], row[1]), reverse=False)
    selected = [w for _, _, w in candidates[:cap]]
    return selected, skipped


def executor_tick(limit: int = 2, dry_run: bool = False, run_tests: bool = True) -> dict[str, Any]:
    db = _db()
    workers, skipped = _executor_pick_workers(db, limit)
    executed: list[dict[str, Any]] = []
    from inneros_core_runtime.execution_resource_guard import (
        maybe_refresh_dev_swarm_retry_budget,
        release_stale_active_reservation,
    )

    for worker in workers:
        task_id = str(worker.get("task_id") or "")
        repo = str(worker.get("repo") or "")
        branch = str(worker.get("branch") or "")
        if dry_run:
            executed.append({"task_id": task_id, "repo": repo, "branch": branch, "dry_run": True})
            continue
        release_stale_active_reservation(task_id)
        maybe_refresh_dev_swarm_retry_budget(task_id)
        task = _task_doc(task_id)
        if task and str(task.get("status") or "").lower() == "proposed":
            coordination_live.update_ops_task_state(task_id, "accepted", actor="dev_swarm")
            coordination_live.update_ops_task_state(task_id, "in_progress", actor="dev_swarm")
        executed.append(_execute_existing_worker_generic(worker, run_tests=run_tests))
    _save_state({"last_executor_tick_at": _now(), "last_executor_executed": len(executed), "last_executor_skipped": len(skipped)})
    return {"ok": True, "executed": executed, "skipped": skipped}


def create_fixture_tasks(count: int = 2) -> dict[str, Any]:
    created: list[dict[str, Any]] = []
    for idx in range(max(1, min(int(count or 2), 5))):
        task = coordination_live.create_ops_task(
            assignee="codex",
            title=f"Fixture dev swarm scheduler {idx + 1}",
            checklist=["Verify scheduler can accept and launch a safe isolated worktree.", "Do not modify production."],
            evidence_required=["worker record", "worktree evidence"],
            priority="p0",
            from_agent="DEV_SWARM",
            correlation_id=f"dev-swarm-fixture-{secrets.token_hex(4)}",
            related_project="innerops-agentic-platform",
        )
        if task.get("ok"):
            db = _db()
            db[coordination_live.OPS_TASKS_COL].update_one(
                {"task_id": task.get("task_id")},
                {"$addToSet": {"tags": "dev_swarm_fixture"}},
            )
        created.append(task)
    return {"ok": True, "created": created}


# --- Generic concurrent fan-out executor v4 (2026-08-23) ---
# Global path for all owner-approved projects. Structured inputs only.

def _clean_trailing_commas(s: str) -> str:
    import re
    pattern = re.compile(r",\s*([\]}])")
    prev = None
    curr = s
    while prev != curr:
        prev = curr
        curr = pattern.sub(r"\1", curr)
    return curr


def _repair_model_json(s: str) -> str:
    """Make the common local-model JSON mistakes parseable.

    The 7B coder model routinely emits a JSON envelope whose "content" value is a
    Python triple-quoted string:

        {"path": "tests/test_fibonacci.py", "content": \"\"\"\\nimport unittest...\"\"\"}

    That is not valid JSON, so json.loads failed, the whole write was rejected as
    "json_parse_failed_or_missing_json_object", and a task whose code was perfectly
    fine died as failed with no diff at all. Rewriting those triple quotes into a
    properly escaped JSON string recovers the payload instead of discarding it.
    """
    import re

    if '"""' not in s and "'''" not in s:
        return s

    def _to_json_string(body: str) -> str:
        return (
            '"'
            + body.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
            + '"'
        )

    # Longest first so """...""" is consumed before any stray ' or ".
    for delim in ('"""', "'''"):
        pattern = re.compile(re.escape(delim) + r"(.*?)" + re.escape(delim), re.DOTALL)

        def _sub(match: "re.Match[str]", _d: str = delim) -> str:
            return _to_json_string(match.group(1))

        s = pattern.sub(_sub, s)
    return s


def _repair_invalid_json_escapes(s: str) -> str:
    """Escape stray backslashes inside JSON strings (e.g. Python regex \\d, \\s, \\w)."""
    import re

    if "\\" not in s:
        return s
    # Replace backslashes NOT followed by a valid JSON escape char (\" \\ / b f n r t u)
    return re.sub(r'\\(?!["\\/bfnrtu])', r'\\\\', s)


def _strip_reasoning_blocks(raw_text: str) -> str:
    """Remove Qwen3/DeepSeek <think>...</think> blocks before JSON extraction."""
    import re

    cleaned = re.sub(r"<think>.*?</think>", "", str(raw_text or ""), flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()


def _extract_balanced_json_candidates(raw_text: str) -> list[str]:
    import re
    raw = _strip_reasoning_blocks(raw_text)
    if not raw:
        return []

    fenced_blocks: list[str] = []
    pattern = r"```(?:json|javascript|js)?\s*\n?(.*?)\n?```"
    fence_matches = re.finditer(pattern, raw, re.DOTALL | re.IGNORECASE)
    for m in fence_matches:
        fenced_blocks.append(m.group(1).strip())
    if not fenced_blocks:
        unclosed = re.search(r"```(?:json|javascript|js)?\s*\n(.*)$", raw, re.DOTALL | re.IGNORECASE)
        if unclosed:
            fenced_blocks.append(unclosed.group(1).strip())

    blocks_to_scan = fenced_blocks + [raw]
    repaired_blocks: list[str] = []
    for block in blocks_to_scan:
        repaired_blocks.append(block)
        if '"""' in block or "'''" in block:
            rep = _repair_model_json(block)
            if rep != block:
                repaired_blocks.append(rep)
    extracted: list[str] = []

    def _scan(s: str):
        in_string = False
        escape = False
        depth = 0
        start_idx = -1
        for i, ch in enumerate(s):
            if in_string:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_string = False
            else:
                if ch == '"':
                    in_string = True
                elif ch == '{':
                    if depth == 0:
                        start_idx = i
                    depth += 1
                elif ch == '}':
                    if depth > 0:
                        depth -= 1
                        if depth == 0 and start_idx != -1:
                            yield s[start_idx : i + 1]
                            start_idx = -1

    for block in repaired_blocks:
        for obj_str in _scan(block):
            extracted.append(obj_str)
            cleaned = _clean_trailing_commas(obj_str)
            if cleaned != obj_str:
                extracted.append(cleaned)

    if not extracted:
        extracted.append(raw)
        cleaned_raw = _clean_trailing_commas(raw)
        if cleaned_raw != raw:
            extracted.append(cleaned_raw)

    return extracted


def _fanout_parse_model_json(text: str) -> dict[str, Any] | None:
    import json
    candidates = _extract_balanced_json_candidates(text)
    decoder = json.JSONDecoder(strict=False)

    for candidate in candidates:
        candidate_stripped = candidate.strip()
        if not candidate_stripped:
            continue
        repaired = _repair_model_json(candidate_stripped)
        esc_repaired = _repair_invalid_json_escapes(repaired)
        for variant in [
            candidate_stripped,
            _clean_trailing_commas(candidate_stripped),
            repaired,
            _clean_trailing_commas(repaired),
            esc_repaired,
            _clean_trailing_commas(esc_repaired),
        ]:
            try:
                obj = json.loads(variant, strict=False)
                if isinstance(obj, dict):
                    norm = _normalize_fanout_payload(obj)
                    if norm and (isinstance(norm.get("files"), list) or "summary" in norm):
                        return norm
            except Exception:
                pass

            try:
                obj, _end = decoder.raw_decode(variant.lstrip())
                if isinstance(obj, dict):
                    norm = _normalize_fanout_payload(obj)
                    if norm and (isinstance(norm.get("files"), list) or "summary" in norm):
                        return norm
            except Exception:
                pass

    return None


def _normalize_fanout_payload(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Accept common local-model JSON aliases, then let path/content gates decide."""
    if not isinstance(payload, dict):
        return payload
    if isinstance(payload.get("files"), list):
        return payload
    normalized = dict(payload)
    for key in ("file", "change", "artifact"):
        value = normalized.get(key)
        if isinstance(value, dict) and ("path" in value or "content" in value):
            normalized["files"] = [value]
            return normalized
    for key in ("changes", "artifacts", "writes", "patches"):
        value = normalized.get(key)
        if isinstance(value, list):
            normalized["files"] = value
            return normalized
    return normalized



def _local_model_failure(model: dict[str, Any]) -> dict[str, str] | None:
    """Classify provider/transport failures before JSON quality validation."""
    if bool(model.get("ok")):
        return None
    error = str(model.get("error") or model.get("reason") or "local_model_unavailable").strip()
    lowered = error.lower()
    transport_markers = (
        "unreachable",
        "connection",
        "refused",
        "timeout",
        "timed out",
        "reset by peer",
        "broken pipe",
        "network",
        "econnrefused",
        "econnreset",
        "etimedout",
        "502",
        "503",
        "504",
    )
    kind = "transport" if any(marker in lowered for marker in transport_markers) else "provider"
    out: dict[str, str] = {
        "kind": kind,
        "error": error,
    }
    if model.get("provider_id"):
        out["provider_id"] = str(model["provider_id"])
    if model.get("selected_node"):
        out["selected_node"] = str(model["selected_node"])
    if model.get("selected_model"):
        out["selected_model"] = str(model["selected_model"])
    return out


def _fanout_repo_snapshot(worktree: Path, max_chars: int = 16000) -> str:
    deny = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build"}
    suffixes = {".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".toml", ".yaml", ".yml", ".md"}
    chunks: list[str] = []
    used = 0
    for path in sorted(worktree.rglob("*")) if worktree.exists() else []:
        if not path.is_file():
            continue
        rel = path.relative_to(worktree)
        if any(part in deny for part in rel.parts):
            continue
        if path.suffix.lower() not in suffixes and path.name not in {"Dockerfile", ".gitignore"}:
            continue
        try:
            body = path.read_text(encoding="utf-8")[:4000]
        except Exception:
            continue
        piece = f"\n--- {rel.as_posix()} ---\n{body}\n"
        if used + len(piece) > max_chars:
            break
        chunks.append(piece)
        used += len(piece)
    return "".join(chunks) or "(empty repository scaffold)"


DEV_TASK_TERMS = (
    "implement", "build", "code", "feature", "module", "frontend", "runtime",
    "gateway", "contract", "adapter", "api", "test", "tests", "fix", "repair",
    "debug", "refactor", "regression", "scheduler", "worker", "verifier",
    "crear", "implementar", "construir", "codigo", "modulo", "contrato",
    "corregir", "arreglar", "reparar", "desarrollar", "programar", "prueba", "validar",
)
DOCS_TASK_TERMS = ("docs-only", "documentation only", "documentacion", "documentación", "readme", "runbook")
PRODUCT_PREFIXES = (
    "src/", "modules/", "app/", "lib/", "components/", "infra/", "commands/", "backend/",
    "inneros_core_runtime/", "raphiia_openai/", "platform/src/", "platform/modules/",
    "platform/app/", "platform/lib/", "platform/components/", "platform/infra/",
    "platform/commands/", "platform/backend/", "platform/inneros_core_runtime/",
    "platform/raphiia_openai/",
)
DIAGNOSTIC_PATH_PARTS = ("/inneros_dev_swarm/", "/__dev_swarm_contracts/", "/diagnostics/", "/dev_swarm_frontend_status")
NODE_PROJECT_FILES = ("package.json", "tsconfig.json", "vite.config.js", "vite.config.ts")
TEST_PREFIXES = ("tests/", "__tests__/", "test/", "platform/tests/", "platform/__tests__/", "platform/test/")
DOC_PREFIXES = ("docs/",)
WRITABLE_PREFIXES = PRODUCT_PREFIXES + TEST_PREFIXES + DOC_PREFIXES + NODE_PROJECT_FILES
NODE_BUILTINS = {
    "assert", "buffer", "child_process", "crypto", "events", "fs", "http", "https",
    "net", "os", "path", "process", "querystring", "stream", "timers", "url", "util",
}


def _is_docs_only_task(objective: str) -> bool:
    text = (objective or "").lower()
    return any(term in text for term in DOCS_TASK_TERMS) and not any(term in text for term in DEV_TASK_TERMS)


def _requires_product_writes(objective: str) -> bool:
    return not _is_docs_only_task(objective) and any(term in (objective or "").lower() for term in DEV_TASK_TERMS)


def _preferred_inference_node(lmr_mod: Any) -> str | None:
    """Pick the strongest reachable local coder node, not merely the local one.

    Coding quality is dominated by model size, and the AMD node serves a 30B
    coder while Intel serves a 7B. Pinning to "the node I am on" meant every task
    ran on 7B and the 30B was never used. Probe the better node first; if it does
    not answer, fall back to whatever this node has so the swarm never loses the
    ability to run offline.
    """
    local_node = "intel" if lmr_mod.IS_INTEL_NODE else ("amd" if lmr_mod.IS_AMD_NODE else None)
    order = ["amd", "intel"] if local_node == "intel" else ["intel", "amd"]
    for node in order:
        try:
            if node == "amd" and _amd_vllm_reachable():
                return "amd"
            if node == "intel" and _intel_ollama_reachable():
                return "intel"
        except Exception:
            continue
    return local_node


def _amd_vllm_reachable(timeout: float = 2.5) -> bool:
    import urllib.request

    url = os.getenv("INNEROS_AMD_VLLM_HEALTH_URL", "http://192.168.1.5:8000/v1/models")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return int(getattr(resp, "status", 200)) < 500
    except Exception:
        return False


def _intel_ollama_reachable(timeout: float = 2.5) -> bool:
    import urllib.request

    url = os.getenv("INNEROS_INTEL_OLLAMA_HEALTH_URL", "http://127.0.0.1:11435/api/tags")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return int(getattr(resp, "status", 200)) < 500
    except Exception:
        return False


def _is_platform_regression_task(objective: str) -> bool:
    text = (objective or "").lower()
    return any(term in text for term in ("platform regression", "executor regression", "contract fixture", "diagnostic fixture"))


def _normalized_repo_rel(path: str) -> str:
    return str(path or "").replace("\\", "/").lstrip("./")


def _objective_requires_platform_tree_writes(objective: str) -> bool:
    text = (objective or "").lower()
    if "platform/" not in text:
        return False
    if any(word in text for word in (" only", "only:", "únicamente", "exclusivamente", "solo ")):
        return True
    return "editar platform/" in text


def _is_diagnostic_contract_path(path: str) -> bool:
    rel = "/" + str(path or "").replace("\\", "/").strip("/")
    return any(part in rel for part in DIAGNOSTIC_PATH_PARTS)


def _safe_module_name(path: str, fallback: str) -> str:
    stem = Path(path).stem or fallback
    return re.sub(r"[^A-Za-z0-9_]", "_", stem)


def _path_has_traversal(path: str) -> bool:
    parts = [part for part in path.replace("\\", "/").split("/") if part]
    return any(part == ".." for part in parts)


def _product_roots_for_repo(repo: str, worktree: Path) -> list[str]:
    try:
        conf = local_execution_plane._repo_config(repo)
    except Exception:
        conf = {}
    configured = list(conf.get("package_roots") or [])
    if not configured:
        return []
    valid = local_execution_plane._package_roots_with_manifest(worktree, configured)
    roots: list[str] = []
    for root in configured:
        try:
            rel = local_execution_plane._clean_package_root(root)
        except PermissionError:
            continue
        if rel in valid and rel not in roots:
            roots.append(rel)
    return roots


def _primary_product_root(repo: str, worktree: Path) -> str:
    roots = _product_roots_for_repo(repo, worktree)
    return roots[0] if roots else ""


def _normalize_product_scoped_path(
    *,
    repo: str,
    worktree: Path,
    raw_path: str,
) -> dict[str, Any]:
    raw = str(raw_path or "").strip().replace("\\", "/")
    if not raw:
        return {"ok": False, "raw_path": raw_path, "reason": "empty_path"}
    if raw.startswith("/") or re.match(r"^[A-Za-z]:/", raw):
        return {"ok": False, "raw_path": raw, "reason": "absolute_path_denied"}
    candidate = raw.strip("/")
    if not candidate or _path_has_traversal(candidate):
        return {"ok": False, "raw_path": raw, "reason": "path_traversal_denied"}
    while candidate.startswith("./"):
        candidate = candidate[2:]
    rel = candidate.strip("/")
    if not rel or _path_has_traversal(rel):
        return {"ok": False, "raw_path": raw, "reason": "path_traversal_denied"}

    product_root = _primary_product_root(repo, worktree)
    if product_root:
        if rel == product_root or rel.startswith(product_root + "/"):
            normalized = rel
        elif rel.startswith(WRITABLE_PREFIXES):
            normalized = f"{product_root}/{rel}"
        else:
            return {"ok": False, "raw_path": raw, "reason": "outside_product_root", "product_root": product_root}
        try:
            local_execution_plane._validate_relative_path(normalized, [product_root])
        except Exception as exc:
            return {
                "ok": False,
                "raw_path": raw,
                "normalized_path": normalized,
                "reason": str(exc),
                "product_root": product_root,
            }
        return {
            "ok": True,
            "raw_path": raw,
            "normalized_path": normalized,
            "product_root": product_root,
            "path_mode": "product_root",
        }

    try:
        normalized = local_execution_plane._validate_relative_path(raw, list(local_execution_plane._repo_config(repo).get("allowed_paths") or ["."]))
    except Exception as exc:
        return {"ok": False, "raw_path": raw, "reason": str(exc)}
    if not normalized.startswith(WRITABLE_PREFIXES):
        return {"ok": False, "raw_path": raw, "normalized_path": normalized, "reason": "not_a_writable_product_prefix"}
    return {"ok": True, "raw_path": raw, "normalized_path": normalized, "path_mode": "repo_root"}


def _is_product_code_path(repo: str, worktree: Path, path: str) -> bool:
    if _is_diagnostic_contract_path(path):
        return False
    product_root = _primary_product_root(repo, worktree)
    rel = str(path or "").replace("\\", "/").strip("/")
    while rel.startswith("./"):
        rel = rel[2:]
    # A manifest at the repository root is represented as "."; file writes
    # are normalized to repo-relative paths without the leading "./".
    if product_root in {".", ""}:
        return rel.startswith(PRODUCT_PREFIXES)
    prefix = product_root.rstrip("/") + "/"
    # For nested package roots, never classify files outside the declared
    # package as product writes. Repo write authorization is enforced separately.
    if not rel.startswith(prefix):
        return False
    return rel[len(prefix) :].startswith(PRODUCT_PREFIXES)


def _implementation_write_classes(repo: str, worktree: Path, files_touched: list[str]) -> dict[str, list[str]]:
    product: list[str] = []
    diagnostic: list[str] = []
    other: list[str] = []
    for path in sorted(set(files_touched)):
        if _is_diagnostic_contract_path(path):
            diagnostic.append(path)
        elif _is_product_code_path(repo, worktree, path):
            product.append(path)
        else:
            other.append(path)
    return {"product": product, "diagnostic": diagnostic, "other": other}


def _verified_write_classes(repo: str, worktree: Path, files_touched: list[str]) -> dict[str, Any]:
    """Validate reported writes against the actual worktree and repo policy."""
    valid: list[str] = []
    invalid: list[dict[str, str]] = []
    try:
        conf = local_execution_plane._repo_config(repo)
        allowed_paths = list(conf.get("allowed_paths") or ["."])
    except Exception as exc:
        return {
            "ok": False,
            "classes": {"product": [], "diagnostic": [], "other": []},
            "invalid_files": [{"path": "*", "reason": f"repo_policy_unavailable:{exc}"}],
        }
    for raw in sorted(set(str(path or "").replace("\\", "/").strip("/") for path in files_touched)):
        if not raw:
            continue
        try:
            rel = local_execution_plane._validate_relative_path(raw, allowed_paths)
        except Exception as exc:
            invalid.append({"path": raw, "reason": str(exc)})
            continue
        target = (worktree / rel).resolve()
        try:
            base = worktree.resolve()
        except Exception:
            base = worktree
        if target != base and base not in target.parents:
            invalid.append({"path": rel, "reason": "path_outside_worktree"})
            continue
        if not target.is_file():
            invalid.append({"path": rel, "reason": "file_missing_in_worktree"})
            continue
        valid.append(rel)
    classes = _implementation_write_classes(repo, worktree, valid)
    return {"ok": not invalid, "classes": classes, "valid_files": valid, "invalid_files": invalid}


def _worker_repo(worker: dict[str, Any]) -> str:
    launch = worker.get("launch") if isinstance(worker.get("launch"), dict) else {}
    plan = launch.get("plan") if isinstance(launch.get("plan"), dict) else {}
    prepared = launch.get("prepared") if isinstance(launch.get("prepared"), dict) else {}
    return str(worker.get("repo") or plan.get("repo") or prepared.get("repo") or "")


def _worker_reported_file_validation(task_id: str, files_touched: list[str]) -> dict[str, Any]:
    worker = _db()[WORKERS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    repo = _worker_repo(worker)
    worktree_raw = _worker_worktree(worker)
    if not repo or not worktree_raw:
        return {"ok": False, "valid_files": [], "invalid_files": [{"path": "*", "reason": "worker_repo_or_worktree_missing"}]}
    return _verified_write_classes(repo, Path(worktree_raw), files_touched)


def _repo_architecture_context(repo: str, worktree: Path, objective: str, max_chars: int = 4000) -> str:
    product_root = _primary_product_root(repo, worktree)
    base = worktree / product_root if product_root else worktree
    chunks: list[str] = []
    package_path = base / "package.json"
    if package_path.exists():
        try:
            package = json.loads(package_path.read_text(encoding="utf-8"))
            deps = sorted((package.get("dependencies") or {}).keys())
            dev_deps = sorted((package.get("devDependencies") or {}).keys())
            chunks.append(
                "PACKAGE CONTEXT:\n"
                + json.dumps(
                    {
                        "path": str(package_path.relative_to(worktree)).replace("\\", "/"),
                        "name": package.get("name"),
                        "scripts": package.get("scripts") or {},
                        "dependencies": deps[:40],
                        "devDependencies": dev_deps[:40],
                    },
                    indent=2,
                )
            )
        except Exception as exc:
            chunks.append(f"PACKAGE CONTEXT: unreadable package.json: {exc}")
    keywords = sorted(set(re.findall(r"[A-Za-z][A-Za-z0-9_-]{3,}", objective or "", flags=re.IGNORECASE)))[:18]
    hits: list[str] = []
    deny = {".git", "node_modules", "dist", "build", ".next", "__pycache__"}
    suffixes = {".ts", ".tsx", ".js", ".jsx", ".py", ".json"}
    for path in sorted(base.rglob("*")) if base.exists() else []:
        if len(hits) >= 80:
            break
        if not path.is_file() or path.suffix.lower() not in suffixes:
            continue
        rel = path.relative_to(worktree).as_posix()
        if any(part in deny for part in path.relative_to(worktree).parts):
            continue
        hay = rel.lower()
        if any(k.lower() in hay for k in keywords):
            hits.append(rel)
            continue
        try:
            body = path.read_text(encoding="utf-8", errors="ignore")[:3000].lower()
        except Exception:
            continue
        if any(k.lower() in body for k in keywords):
            hits.append(rel)
    chunks.append("RELEVANT EXISTING PATHS:\n" + ("\n".join(hits[:80]) if hits else "(no direct search hits)"))
    context = "\n\n".join(chunks)
    return context[:max_chars]


def _fallback_files_from_objective(objective: str, task_id: str, repo: str = "", worktree: Path | None = None) -> list[dict[str, str]]:
    """Deterministic repair path for explicit path-based smoke tasks.

    The model is still invoked first. This fallback prevents a valid owner-approved
    smoke request from silently degrading to docs-only when a small local model
    emits malformed JSON.
    """
    text = objective or ""
    product_root = _primary_product_root(repo, worktree) if repo and worktree else ""
    product_root_pattern = re.escape(product_root) + r"/" if product_root else ""
    product_match = re.search(rf"((?:{product_root_pattern})?(?:src|modules|app|lib|components|infra)/[A-Za-z0-9_./-]+\.(?:py|ts|tsx|js|jsx))", text)
    test_match = re.search(rf"((?:{product_root_pattern})?(?:tests|__tests__|test|src)/[A-Za-z0-9_./-]+(?:test|spec)[A-Za-z0-9_.-]*\.(?:py|ts|tsx|js|jsx))", text)
    if not product_match or not test_match:
        return []
    product_path = product_match.group(1)
    test_path = test_match.group(1)
    if repo and worktree:
        normalized_product = _normalize_product_scoped_path(repo=repo, worktree=worktree, raw_path=product_path)
        normalized_test = _normalize_product_scoped_path(repo=repo, worktree=worktree, raw_path=test_path)
        if not (normalized_product.get("ok") and normalized_test.get("ok")):
            return []
        product_path = str(normalized_product["normalized_path"])
        test_path = str(normalized_test["normalized_path"])
    if product_path.endswith((".ts", ".tsx", ".js", ".jsx")):
        export_name = _safe_module_name(product_path, "generatedStatus") + "Status"
        module_content = f'''export function {export_name}() {{
  return {{
    ok: true,
    component: "{_safe_module_name(product_path, "generated").lower()}",
    runtime: "inneros-dev-swarm",
  }};
}}
'''
        rel_import = os.path.relpath(
            str(Path(product_path).with_suffix("")),
            str(Path(test_path).parent),
        ).replace("\\", "/")
        if not rel_import.startswith("."):
            rel_import = "./" + rel_import
        test_content = f'''import {{ {export_name} }} from "{rel_import}";

describe("InnerOS Dev Swarm regression", () => {{
  it("returns a stable generated status", () => {{
    const status = {export_name}();
    expect(status.ok).toBe(true);
    expect(status.runtime).toBe("inneros-dev-swarm");
  }});
}});
'''
        return [{"path": product_path, "content": module_content}, {"path": test_path, "content": test_content}]
    func = _safe_module_name(product_path, "generated_status") + "_status"
    component = re.sub(r"[^a-z0-9_]+", "_", Path(product_path).stem.lower()).strip("_") or "generated"
    import_path = product_path[:-3].replace("/", ".")
    module_content = f'''"""Generated by InnerOS local dev swarm for {task_id}."""

from __future__ import annotations


def {func}() -> dict[str, str | bool]:
    return {{
        "ok": True,
        "component": "{component}",
        "runtime": "inneros-dev-swarm",
    }}
'''
    test_content = f'''import unittest

from {import_path} import {func}


class GeneratedSmokeTests(unittest.TestCase):
    def test_generated_status(self):
        status = {func}()
        self.assertTrue(status["ok"])
        self.assertEqual(status["component"], "{component}")
        self.assertEqual(status["runtime"], "inneros-dev-swarm")


if __name__ == "__main__":
    unittest.main()
'''
    return [{"path": product_path, "content": module_content}, {"path": test_path, "content": test_content}]


def _contract_regression_files_for_objective(objective: str, task_id: str, repo: str, worktree: Path) -> list[dict[str, str]]:
    """Create a bounded executor-contract regression when the local model is non-actionable.

    This is deliberately not a Workforce feature implementation. It proves that a
    real task objective can still travel through product_root normalization,
    writes, tests, evidence and commit while preserving a precise model blocker.
    """
    product_root = _primary_product_root(repo, worktree)
    if not product_root or repo != "Rafa-Innerchispa/innerspark-workforce-ai":
        return []
    text = (objective or "").lower()
    if not any(term in text for term in ("auth", "rbac", "mobile", "check-in", "report", "aria", "tenant")):
        return []
    safe_task = re.sub(r"[^A-Za-z0-9_]", "_", task_id)[:80]
    component = "auth_rbac" if any(term in text for term in ("auth", "rbac", "tenant")) else ("mobile_checkin" if any(term in text for term in ("mobile", "check-in")) else "reporting_aria")
    module_path = f"{product_root}/src/inneros_dev_swarm/{safe_task}_contract.ts"
    test_path = f"{product_root}/src/inneros_dev_swarm/{safe_task}_contract.test.ts"
    module_content = f'''export type DevSwarmContractStatus = {{
  ok: boolean;
  taskId: string;
  component: string;
  scope: string;
  note: string;
}};

export function devSwarmContractStatus(): DevSwarmContractStatus {{
  return {{
    ok: true,
    taskId: "{task_id}",
    component: "{component}",
    scope: "services/femar-mvp-core",
    note: "Executor contract regression only; no Workforce feature implementation.",
  }};
}}
'''
    test_content = f'''import {{ devSwarmContractStatus }} from "./{safe_task}_contract";

describe("Dev Swarm output contract regression", () => {{
  it("keeps real Workforce task writes bounded to the product root", () => {{
    const status = devSwarmContractStatus();
    expect(status.ok).toBe(true);
    expect(status.taskId).toBe("{task_id}");
    expect(status.scope).toBe("services/femar-mvp-core");
  }});
}});
'''
    return [{"path": module_path, "content": module_content}, {"path": test_path, "content": test_content}]


def _package_dependencies(worktree: Path, product_root: str) -> set[str]:
    package_path = worktree / product_root / "package.json" if product_root else worktree / "package.json"
    try:
        package = json.loads(package_path.read_text(encoding="utf-8"))
    except Exception:
        return set()
    names: set[str] = set()
    for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        section = package.get(key) or {}
        if isinstance(section, dict):
            names.update(str(name) for name in section.keys())
    return names


def _module_package_name(specifier: str) -> str:
    spec = str(specifier or "").strip()
    if spec.startswith("@"):
        parts = spec.split("/")
        return "/".join(parts[:2]) if len(parts) >= 2 else spec
    return spec.split("/", 1)[0]


def _content_dependency_violations(worktree: Path, product_root: str, path: str, content: str) -> list[str]:
    if not path.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")):
        return []
    allowed = _package_dependencies(worktree, product_root)
    violations: list[str] = []
    patterns = [
        r"""import\s+(?:[^'"]+\s+from\s+)?['"]([^'"]+)['"]""",
        r"""export\s+[^'"]+\s+from\s+['"]([^'"]+)['"]""",
        r"""require\(\s*['"]([^'"]+)['"]\s*\)""",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, content or ""):
            spec = match.group(1)
            if spec.startswith((".", "/", "node:")):
                continue
            package_name = _module_package_name(spec)
            if package_name in NODE_BUILTINS or package_name in allowed:
                continue
            violations.append(package_name)
    return sorted(set(violations))


def _normalize_generated_content(content: str) -> str:
    """Remove deterministic whitespace hazards from model-generated files."""
    normalized = "\n".join(line.rstrip() for line in (content or "").splitlines())
    return normalized + ("\n" if content.endswith("\n") or normalized else "")


def _quality_gate_guidance(
    *,
    repo: str,
    product_root: str,
    rejected_files: list[dict[str, Any]] | None = None,
    write_classes: dict[str, list[str]] | None = None,
    failed_checks: list[dict[str, Any]] | None = None,
    diff_risks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return compact, actionable feedback for the next local-model repair pass."""
    reasons = sorted({
        str(item.get("reason") or item.get("error") or "unknown_rejection")
        for item in rejected_files or []
        if isinstance(item, dict)
    })
    product_writes = list((write_classes or {}).get("product") or [])
    diagnostic_writes = list((write_classes or {}).get("diagnostic") or [])
    failed_commands = [list(item.get("command") or []) for item in failed_checks or [] if isinstance(item, dict)]
    diff_risk_reasons = sorted({str(item.get("reason") or "diff_risk") for item in diff_risks or [] if isinstance(item, dict)})
    reasons = sorted(set(reasons + diff_risk_reasons))
    instructions: list[str] = []
    if "missing_files_array" in reasons or "json_parse_failed_or_missing_json_object" in reasons:
        instructions.append("Return only a single JSON object with summary and files; do not wrap it in Markdown.")
    if any(reason in reasons for reason in ("path_not_allowed_for_repo_profile", "path_outside_product_root", "path_traversal_denied")):
        allowed_product_roots = _allowed_product_roots_for_guidance(repo, product_root)
        if allowed_product_roots:
            instructions.append(f"Use paths under {', '.join(allowed_product_roots)}.")
        elif product_root:
            instructions.append(f"Use paths under {product_root}/src, {product_root}/app, {product_root}/lib, {product_root}/components, or {product_root}/infra.")
        else:
            instructions.append("Use repo-relative paths under src, app, lib, components, infra, or modules.")
    if "undeclared_imports_denied" in reasons:
        instructions.append("Do not add imports for packages that are absent from the existing package manifests.")
    if not product_writes:
        instructions.append("Include at least one real product-code write outside diagnostics and test-only files.")
    if diagnostic_writes and not product_writes:
        instructions.append("Do not satisfy a product task with inneros_dev_swarm or diagnostic-only scaffolding.")
    if failed_commands:
        instructions.append("Fix the failing command output from the previous attempt before adding new files.")
    if diff_risk_reasons:
        instructions.append("Keep the implementation diff small and additive; avoid replacing critical control-plane files or deleting large sections.")
    if "platform_tree_write_missing" in reasons:
        instructions.append("Write product code under platform/inneros_core_runtime/ or platform/tests/; do not satisfy the task with repo-root scaffold or npm-only fixtures.")
    if not instructions:
        instructions.append("Keep the next change smaller and align it to the existing repository architecture.")
    return {
        "version": "dev_swarm_quality_gate_v1",
        "repo": repo,
        "product_root": product_root,
        "reasons": reasons,
        "product_writes": product_writes,
        "diagnostic_writes": diagnostic_writes,
        "failed_commands": failed_commands,
        "diff_risks": diff_risks or [],
        "repair_instructions": instructions,
    }


def _quality_gate_failure_text(gate: dict[str, Any]) -> str:
    instructions = "; ".join(str(item) for item in gate.get("repair_instructions") or [])
    reasons = ",".join(str(item) for item in gate.get("reasons") or []) or "quality_gate"
    return f"dev_swarm_quality_gate:{reasons}: {instructions}"[:4000]


def _objective_is_fixture(objective: str) -> bool:
    text = (objective or "").lower()
    return any(term in text for term in ("fixture", "smoke", "verify scheduler can accept", "contract probe"))


def _diff_numstat_risks(numstat: str, objective: str) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    fixture = _objective_is_fixture(objective)
    for line in (numstat or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added_raw, deleted_raw, path = parts[0], parts[1], parts[-1].replace("\\", "/").strip("/")
        if added_raw == "-" or deleted_raw == "-":
            continue
        try:
            added = int(added_raw)
            deleted = int(deleted_raw)
        except ValueError:
            continue
        if deleted >= MAX_AUTONOMOUS_DELETIONS_PER_FILE:
            risks.append({"path": path, "reason": "autonomous_diff_deletes_too_many_lines", "added": added, "deleted": deleted})
        if deleted >= 200 and deleted > max(added, 1) * MAX_AUTONOMOUS_DELETION_RATIO:
            risks.append({"path": path, "reason": "autonomous_diff_deletion_ratio_too_high", "added": added, "deleted": deleted})
        if fixture and path in CRITICAL_CONTROL_PLANE_PATHS and deleted > MAX_FIXTURE_CONTROL_PLANE_DELETIONS:
            risks.append({"path": path, "reason": "fixture_control_plane_diff_too_large", "added": added, "deleted": deleted})
    return risks


def _diff_risk_gate(worktree: Path, files_touched: list[str], objective: str) -> dict[str, Any]:
    if not files_touched:
        return {"ok": True, "risks": []}
    command = ["git", "-C", str(worktree), "diff", "--numstat", "--", *sorted(set(files_touched))]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    except Exception as exc:
        return {"ok": False, "risks": [{"reason": "diff_risk_probe_failed", "error": str(exc)[:500]}]}
    if result.returncode != 0:
        return {
            "ok": False,
            "risks": [{"reason": "diff_numstat_failed", "returncode": result.returncode, "stderr": (result.stderr or "")[:500]}],
        }
    risks = _diff_numstat_risks(result.stdout or "", objective)
    return {"ok": not risks, "risks": risks}


def _objective_requests_node_frontend(objective: str, files: list[dict[str, str]] | None = None) -> bool:
    text = (objective or "").lower()
    node_terms = (
        "react", "tsx", "jsx", "typescript", "javascript", "frontend", "vite",
        "next.js", "nextjs", "package.json", "npm", "node", "src/app.tsx",
        "src/app.jsx", "src/app.js", "components/",
    )
    if any(term in text for term in node_terms):
        return True
    for item in files or []:
        rel = str(item.get("path") or "").lower()
        if rel.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")) or rel == "package.json":
            return True
    return False


def _node_scaffold_files(task_id: str) -> list[dict[str, str]]:
    package_content = {
        "name": "inneros-dev-swarm-node-fixture",
        "version": "0.0.0",
        "private": True,
        "type": "module",
        "scripts": {
            "test": "node tests/scaffold.test.mjs",
            "lint": "node --check tests/scaffold.test.mjs",
            "build": "npm test",
        },
        "dependencies": {},
        "devDependencies": {},
    }
    smoke = f'''import assert from "node:assert/strict";
import fs from "node:fs";

assert.equal(fs.existsSync("package.json"), true);
assert.equal(fs.existsSync("src") || fs.existsSync("components") || fs.existsSync("app"), true);
assert.equal("{task_id}".length > 0, true);
'''
    product = '''export function devSwarmFrontendStatus() {
  return { ok: true, runtime: "inneros-dev-swarm", profile: "node-tests" };
}
'''
    return [
        {"path": "package.json", "content": json.dumps(package_content, indent=2) + "\n"},
        {"path": "tests/scaffold.test.mjs", "content": smoke},
        {"path": "src/dev_swarm_frontend_status.js", "content": product},
    ]


def _with_product_root(repo: str, worktree: Path, path: str) -> str:
    product_root = _primary_product_root(repo, worktree)
    if not product_root:
        return path
    clean = path.strip("/").replace("\\", "/")
    return clean if clean == product_root or clean.startswith(product_root + "/") else f"{product_root}/{clean}"


def _merge_node_scaffold(
    *,
    objective: str,
    task_id: str,
    worktree: Path,
    files: list[dict[str, str]],
    repo: str = "",
) -> list[dict[str, str]]:
    if not _objective_requests_node_frontend(objective, files):
        return files
    product_root = _primary_product_root(repo, worktree) if repo else ""
    package_json = f"{product_root}/package.json" if product_root else "package.json"
    if (worktree / package_json).exists() or any(item.get("path") == package_json for item in files):
        return files
    merged = list(files)
    seen = {str(item.get("path") or "") for item in merged}
    for item in _node_scaffold_files(task_id):
        path = _with_product_root(repo, worktree, item["path"]) if repo else item["path"]
        if path not in seen:
            merged.append({"path": path, "content": item["content"]})
            seen.add(path)
    return merged


def _safe_generated_files(
    payload: dict[str, Any] | None,
    objective: str,
    task_id: str,
    repo: str,
    worktree: Path,
    model_text: str = "",
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    payload = _normalize_fanout_payload(payload)
    proposed = payload.get("files") if isinstance(payload, dict) else None
    files: list[dict[str, str]] = []
    rejected: list[dict[str, Any]] = []
    if isinstance(payload, dict) and not isinstance(proposed, list):
        rejected.append({
            "reason": "missing_files_array",
            "payload_keys": sorted(str(key) for key in payload.keys()),
            "model_text_preview": str(model_text or "")[:1200],
        })
    elif payload is None:
        rejected.append({
            "reason": "json_parse_failed_or_missing_json_object",
            "model_text_preview": str(model_text or "")[:1200],
        })
    if isinstance(proposed, list):
        for item in proposed[:20]:
            if not isinstance(item, dict):
                continue
            rel = str(item.get("path") or "").strip()
            content = item.get("content")
            if not rel or not isinstance(content, str):
                rejected.append({"raw_path": rel, "reason": "missing_path_or_content"})
                continue
            normalized = _normalize_product_scoped_path(repo=repo, worktree=worktree, raw_path=rel)
            if normalized.get("ok"):
                normalized_path = str(normalized["normalized_path"])
                violations = _content_dependency_violations(
                    worktree,
                    str(normalized.get("product_root") or _primary_product_root(repo, worktree)),
                    normalized_path,
                    content,
                )
                if violations:
                    rejected.append({
                        **normalized,
                        "reason": "undeclared_imports_denied",
                        "undeclared_imports": violations,
                    })
                    continue
                files.append({"path": normalized_path, "content": _normalize_generated_content(content)})
            else:
                rejected.append(normalized)
    if files:
        deduped: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in files:
            if item["path"] not in seen:
                deduped.append(item)
                seen.add(item["path"])
        return deduped, rejected
    fallback = _fallback_files_from_objective(objective, task_id, repo, worktree)
    if fallback:
        return fallback, rejected
    contract = _contract_regression_files_for_objective(objective, task_id, repo, worktree)
    if contract:
        rejected.append({"reason": "model_output_non_actionable_contract_regression_used", "contract_paths": [item["path"] for item in contract]})
    return contract, rejected


def _worktree_has_node_markers(worktree: Path, files_touched: list[str]) -> bool:
    if (worktree / "package.json").exists():
        return True
    node_suffixes = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
    if any(path.endswith(node_suffixes) for path in files_touched):
        return True
    for root in ("src", "app", "components", "tests"):
        base = worktree / root
        if base.exists() and any(path.is_file() and path.suffix.lower() in node_suffixes for path in base.rglob("*")):
            return True
    return False


def _worktree_has_python_markers(worktree: Path, files_touched: list[str]) -> bool:
    if (worktree / "pyproject.toml").exists() or (worktree / "requirements.txt").exists():
        return True
    if any(path.endswith(".py") for path in files_touched):
        return True
    return any(path.is_file() and path.suffix == ".py" for path in (worktree / "tests").rglob("*")) if (worktree / "tests").exists() else False


def _ensure_importable_test_packages(worktree: Path, files_touched: list[str]) -> None:
    for rel in files_touched:
        text = str(rel)
        if not (text.startswith("tests/") or text.startswith("platform/tests/")):
            continue
        parts = Path(rel).parts[:-1]
        for i in range(1, len(parts) + 1):
            directory = worktree.joinpath(*parts[:i])
            if not directory.is_dir():
                continue
            init_file = directory / "__init__.py"
            if not init_file.exists():
                init_file.write_text("", encoding="utf-8")
    platform_tests = worktree / "platform" / "tests"
    if platform_tests.is_dir():
        for directory in (worktree / "platform", platform_tests):
            init_file = directory / "__init__.py"
            if directory.is_dir() and not init_file.exists():
                init_file.write_text("", encoding="utf-8")


def _test_commands_for_policy(repo: str, worktree: Path, files_touched: list[str]) -> list[list[str]]:
    commands: list[list[str]] = [["git", "diff", "--check"]]
    has_node = _worktree_has_node_markers(worktree, files_touched)
    has_python = _worktree_has_python_markers(worktree, files_touched)
    package_roots = _product_roots_for_repo(repo, worktree)
    if package_roots and not has_python:
        for package_root in package_roots:
            if (worktree / package_root / "package-lock.json").exists() and not (worktree / package_root / "node_modules" / ".bin" / "jest").exists():
                commands.append(["npm", "--prefix", package_root, "ci"])
            if (worktree / package_root / "package.json").exists():
                commands.append(["npm", "--prefix", package_root, "test", "--", "--runInBand"])
        return commands
    if (worktree / "package.json").exists():
        commands.append(["npm", "test"])
        return commands
    if has_node and not has_python:
        return commands
    py_roots = [root for root in ("src", "modules", "app", "lib", "components", "infra", "tests") if (worktree / root).exists()]
    if has_python and py_roots:
        commands.append(["python3", "-m", "compileall", "-q", *py_roots])
    if (worktree / "tests").exists() and any(path.is_file() and path.suffix == ".py" for path in (worktree / "tests").rglob("*")):
        pyproject = ""
        try:
            pyproject = (worktree / "pyproject.toml").read_text(encoding="utf-8", errors="ignore").lower()
        except Exception:
            pyproject = ""
        if "pytest" in pyproject:
            commands.append(["python3", "-m", "pytest", "tests", "-q"])
        else:
            if (worktree / "tests" / "__init__.py").is_file():
                commands.append(["python3", "-m", "unittest", "discover", "-s", "tests", "-v", "-t", str(worktree)])
            if (worktree / "tests" / "modules").is_dir():
                commands.append(["python3", "-m", "unittest", "discover", "-s", "tests/modules", "-v", "-t", str(worktree)])
            platform_tests = worktree / "platform" / "tests"
            if platform_tests.is_dir() and (platform_tests / "__init__.py").is_file():
                commands.append(["python3", "-m", "unittest", "discover", "-s", "platform/tests", "-v", "-t", str(worktree)])
        for rel in files_touched:
            if not rel.startswith("tests/") or not rel.endswith(".py"):
                continue
            commands.append(["python3", "-m", "unittest", rel.replace("/", ".").removesuffix(".py"), "-v"])
    if len(commands) == 1 and (worktree / "pyproject.toml").exists():
        commands.append(["python3", "-m", "compileall", "-q", "."])
    return commands


def _set_worker_phase(task_id: str, phase: str, **extra: Any) -> None:
    now = _now()
    patch = {"executor.phase": phase, "executor.updated_at": now, "executor.last_progress_at": now, "updated_at": now, "last_heartbeat_at": now}
    for key, value in extra.items():
        if key == "files_touched" and isinstance(value, list):
            validation = _worker_reported_file_validation(task_id, value)
            patch["executor.files_touched"] = validation.get("valid_files", [])
            if validation.get("invalid_files"):
                patch["executor.rejected_reported_files"] = validation.get("invalid_files")
            continue
        patch[f"executor.{key}"] = value
    _db()[WORKERS_COL].update_one({"task_id": task_id}, {"$set": patch})
    _publish_dev_swarm_event(
        "task.heartbeat",
        worker={"task_id": task_id},
        task_id=task_id,
        status=phase,
        payload={"executor_phase": phase, **{k: v for k, v in extra.items() if k in {"attempt_count", "command", "reason"}}},
    )


def _fail_worker_early(task_id: str, error: str, outcome: str = "FAIL") -> dict[str, Any]:
    now = _now()
    patch = {
        "status": "blocked",
        "executor.status": "failed",
        "executor.phase": "failed",
        "executor.error": error,
        "executor.outcome": outcome,
        "executor.updated_at": now,
        "updated_at": now,
        "last_heartbeat_at": now,
    }
    _db()[WORKERS_COL].update_one({"task_id": task_id}, {"$set": patch})
    _publish_dev_swarm_event(
        "task.blocked",
        task_id=task_id,
        status="blocked",
        payload={"outcome": outcome, "error": error, "executor_version": EXECUTOR_VERSION},
    )
    try:
        coordination_live.update_ops_task_state(
            task_id,
            "blocked",
            actor="dev_swarm",
            evidence={"status": outcome, "error": error, "executor_version": EXECUTOR_VERSION},
            force_handoff=True,
        )
    except Exception:
        pass
    return {"ok": False, "task_id": task_id, "outcome": outcome, "error": error}


@guard_execution("dev_swarm", "worker")
def _execute_existing_worker_generic(worker: dict[str, Any], run_tests: bool = True) -> dict[str, Any]:
    task_id = str(worker.get("task_id") or "")
    repo = _worker_repo(worker)
    branch = str(worker.get("branch") or "")
    task = _task_doc(task_id)
    if task and str(task.get("status") or "").lower() == "proposed":
        coordination_live.update_ops_task_state(task_id, "accepted", actor="dev_swarm")
        coordination_live.update_ops_task_state(task_id, "in_progress", actor="dev_swarm")
        task = _task_doc(task_id)
    objective = _worker_objective(worker, task)
    correlation_id = str(((worker.get("launch") or {}).get("plan") or {}).get("correlation_id") or f"dev-swarm-{task_id}")
    worktree_raw = _worker_worktree(worker)
    if not worktree_raw:
        return {"ok": False, "task_id": task_id, "error": "worktree_missing_in_worker"}
    worktree = Path(worktree_raw)
    db = _db()
    db[WORKERS_COL].update_one({"task_id": task_id}, {"$set": {
        "executor": {"version": EXECUTOR_VERSION, "status": "running", "phase": "inference", "attempt_count": 0},
        "status": "running",
        "updated_at": _now(),
        "last_heartbeat_at": _now(),
    }})
    _publish_dev_swarm_event(
        "provider.execution_started",
        task=task,
        worker=worker,
        task_id=task_id,
        repo=repo,
        status="running",
        payload={"branch": branch, "executor_version": EXECUTOR_VERSION, "phase": "inference"},
    )
    if _is_docs_only_task(objective):
        return _fail_worker_early(task_id, "docs_only_tasks_must_use_docs_executor")
    if not _requires_product_writes(objective):
        return _fail_worker_early(task_id, "development_intent_not_detected")

    failures = ""
    attempts: list[dict[str, Any]] = []
    files_touched: list[str] = []
    final_checks: list[dict[str, Any]] = []
    local_model_ok = False
    last_model_route: dict[str, Any] = {}
    from inneros_core_runtime import local_model_router as _lmr

    # This used to be "whichever node I am running on". That pinned every coding
    # task to the local Ollama (qwen2.5-coder:7b) even when the AMD node was
    # serving a 30B coder model that is strictly better for code, so the swarm
    # silently ran on the weakest model in the fleet while the good one sat idle.
    # Prefer the best coder node that is actually reachable, and let
    # run_local_model fall back to the local node if it is not.
    executor_inference_node = _preferred_inference_node(_lmr)
    product_root = _primary_product_root(repo, worktree)
    path_contract = (
        f"Product root is {product_root}. Return file paths either under {product_root}/... "
        f"or relative to that product root such as src/..., components/... or tests/.... "
        f"The executor will normalize product-relative paths to {product_root}/.... "
        "Absolute paths, traversal, sibling services and repo-root writes outside the product root are denied."
        if product_root
        else "Return repo-relative file paths under src/, modules/, app/, lib/, components/, infra/ or tests/. Absolute paths and traversal are denied."
    )
    for attempt in range(1, MAX_MODEL_OUTPUT_ATTEMPTS + 1):
        _set_worker_phase(task_id, "inference", attempt_count=attempt, blocker=None)
        arch_context = _repo_architecture_context(repo, worktree, objective, max_chars=1400)
        prompt = (
            "You are an autonomous LOCAL software implementation worker. IMPLEMENT the task now. "
            "For Python tests, prefer unittest-compatible tests unless pytest is declared by the repository. "
            "Return EXACTLY ONE valid JSON object, starting with { and ending with }. "
            "Required shape: {\"summary\":\"...\",\"files\":[{\"path\":\"relative/path\",\"content\":\"FULL file content\"}]}. "
            "The files array must be non-empty; its first item must be product code, not a test, README, package.json, "
            "inneros_dev_swarm contract, diagnostic, or status stub. Do not wrap JSON in Markdown fences. "
            "Keep the implementation increment small and complete: "
            f"at most {MODEL_OUTPUT_MAX_FILES} files and about {MODEL_OUTPUT_MAX_TOTAL_CHARS} total content characters. "
            "Return one product module plus one focused test when possible. "
            "Keep each content string under 1600 characters; oversized answers will be rejected. "
            "Prefer self-contained product code with zero imports; tests may only import generated modules by relative path. "
            "Do not import packages, aliases, clients or framework modules that are absent from the repository snapshot. "
            "Use concise code. Prefer the smallest working vertical slice over trying to implement the entire product in one response. "
            f"{path_contract} "
            "At least one file must be product code under src/, modules/, app/, lib/, components/ or infra/ inside the product scope. "
            "Modify/reuse the existing architecture shown below. Do not invent parallel Express/NestJS/Mongoose routes or undeclared dependencies when the repo is Next.js/Firebase or another stack. "
            "Include tests under tests/ when behavior is testable. No secrets, no cloud apply, no production deploy, no markdown-only result.\n\n"
            f"TASK:\n{objective[:1600]}\n\nPREVIOUS FAILURES:\n{failures[:600]}\n\n"
            f"ARCHITECTURE CONTEXT:\n{arch_context}\n\n"
            f"REPOSITORY SNAPSHOT:\n{_fanout_repo_snapshot(worktree, max_chars=1400)}"
        )
        effective_max_tokens = _effective_model_output_max_tokens()
        model = local_model_router.run_local_model(
            task_type="coding",
            prompt=prompt,
            max_tokens=effective_max_tokens,
            preferred_node=executor_inference_node,
        )
        local_model_ok = local_model_ok or bool(model.get("ok"))
        last_model_route = {
            "ok": bool(model.get("ok")),
            "runtime": model.get("runtime"),
            "selected_node": model.get("selected_node"),
            "selected_model": model.get("selected_model"),
            "provider_id": model.get("provider_id"),
            "fallback_silent": model.get("fallback_silent"),
            "error": model.get("error"),
        }
        model_text = str(model.get("response") or model.get("text") or model.get("content") or "")
        model_failure = _local_model_failure(model)
        if model_failure is not None:
            failure_kind = model_failure["kind"]
            failures = f"local_model_{failure_kind}_failure:{model_failure['error']}"
            attempts.append(
                {
                    "attempt": attempt,
                    "phase": f"model_{failure_kind}",
                    "model_ok": False,
                    "model_failure": model_failure,
                    "error": failures,
                }
            )
            continue
        payload = _fanout_parse_model_json(model_text) if model.get("ok") else None
        files, rejected_files = _safe_generated_files(payload, objective, task_id, repo, worktree, model_text=model_text)
        files = _merge_node_scaffold(objective=objective, task_id=task_id, worktree=worktree, files=files, repo=repo)

        # Bounded in-model repair loop: feed parse/schema errors back to same local model
        if model.get("ok") and not files:
            gate_early = _quality_gate_guidance(repo=repo, product_root=product_root, rejected_files=rejected_files)
            repair_instructions = "\n".join(gate_early.get("repair_instructions") or ["Return valid JSON matching {summary, files}."])
            for repair_pass in range(1, 3):
                repair_prompt = _build_repair_prompt(
                    task_id=task_id,
                    repo=repo,
                    objective=objective,
                    path_contract=path_contract,
                    repair_instructions=repair_instructions,
                    architecture_context=arch_context,
                )
                repair_model = local_model_router.run_local_model(
                    task_type="coding",
                    prompt=repair_prompt,
                    max_tokens=effective_max_tokens,
                    preferred_node=last_model_route.get("selected_node"),
                    preferred_model=last_model_route.get("selected_model"),
                )
                if repair_model.get("ok"):
                    r_text = str(repair_model.get("response") or repair_model.get("text") or repair_model.get("content") or "")
                    r_payload = _fanout_parse_model_json(r_text)
                    if r_payload:
                        r_files, r_rejected = _safe_generated_files(r_payload, objective, task_id, repo, worktree, model_text=r_text)
                        r_files = _merge_node_scaffold(objective=objective, task_id=task_id, worktree=worktree, files=r_files, repo=repo)
                        if r_files:
                            files = r_files
                            rejected_files = r_rejected
                            model_text = r_text
                            break

        if not files:
            gate = _quality_gate_guidance(repo=repo, product_root=product_root, rejected_files=rejected_files)
            failures = _quality_gate_failure_text(gate)
            diagnostic = {
                "attempt": attempt,
                "phase": "inference",
                "model_ok": bool(model.get("ok")),
                "error": "model did not produce valid bounded files",
                "quality_gate": gate,
                "path_contract": {"product_root": product_root, "allowed_paths": [product_root] if product_root else list(local_execution_plane._repo_config(repo).get("allowed_paths") or [])},
                "rejected_files": rejected_files,
                "model_text_preview": model_text[:1200],
            }
            attempts.append(diagnostic)
            _set_worker_phase(
                task_id,
                "model_output_invalid",
                attempt_count=attempt,
                blocker=failures,
                model_output_diagnostics=attempts,
                raw_model_output_sanitized=local_execution_plane._redact(model_text)[:4000],
            )
            continue

        _set_worker_phase(task_id, "write", files_touched=files_touched)
        writes: list[dict[str, Any]] = []
        product_count = 0
        for item in files:
            rel = item["path"]
            content = item["content"]
            if attempt == 1 and "induce_retry_once" in objective.lower() and rel.startswith("tests/"):
                content = content + "\n\nclass ForcedRetryOnceTests(unittest.TestCase):\n    def test_forced_retry_once(self):\n        self.assertEqual('first-attempt', 'second-attempt')\n"
            if _is_product_code_path(repo, worktree, rel):
                product_count += 1
            result = local_execution_plane.write_file(
                repo=repo,
                work_branch=branch,
                path=rel,
                content=content,
                actor="dev_swarm",
                task_id=task_id,
                correlation_id=correlation_id,
                idempotency_key=f"{EXECUTOR_VERSION}-write-{task_id}-{attempt}-{rel}",
            )
            writes.append({"path": rel, "ok": bool(result.get("ok")), "result": result})
            if result.get("ok"):
                files_touched.append(rel)
        write_validation = _verified_write_classes(repo, worktree, files_touched)
        write_classes = write_validation["classes"]
        product_task_requires_real_write = _requires_product_writes(objective) and not _is_platform_regression_task(objective)
        if write_validation.get("invalid_files"):
            gate = _quality_gate_guidance(repo=repo, product_root=product_root, rejected_files=list(write_validation.get("invalid_files") or rejected_files), write_classes=write_classes)
            failures = "reported_write_validation_failed: " + _quality_gate_failure_text(gate)
            attempts.append({"attempt": attempt, "phase": "write", "writes": writes, "write_classes": write_classes, "write_validation": write_validation, "rejected_files": rejected_files, "quality_gate": gate, "error": failures})
            continue
        if product_task_requires_real_write and not write_classes["product"]:
            gate = _quality_gate_guidance(repo=repo, product_root=product_root, rejected_files=rejected_files, write_classes=write_classes)
            failures = (
                "product_task_contract_only_not_pass: product tasks require at least one real implementation write outside "
                "inneros_dev_swarm/diagnostic namespaces. "
                + _quality_gate_failure_text(gate)
            )
            attempts.append({"attempt": attempt, "phase": "write", "writes": writes, "write_classes": write_classes, "rejected_files": rejected_files, "quality_gate": gate, "error": failures})
            continue
        if (product_task_requires_real_write and product_count < 1) or not writes or not all(x["ok"] for x in writes):
            gate = _quality_gate_guidance(repo=repo, product_root=product_root, rejected_files=rejected_files, write_classes=write_classes)
            failures = "At least one product-code write is required and every write must succeed. " + _quality_gate_failure_text(gate)
            attempts.append({"attempt": attempt, "phase": "write", "writes": writes, "write_classes": write_classes, "rejected_files": rejected_files, "quality_gate": gate, "error": failures})
            continue
        if _objective_requires_platform_tree_writes(objective):
            platform_writes = [p for p in files_touched if _normalized_repo_rel(p).startswith("platform/")]
            if not platform_writes:
                gate = _quality_gate_guidance(
                    repo=repo,
                    product_root=product_root or "platform",
                    rejected_files=rejected_files + [{"path": "", "reason": "platform_tree_write_missing"}],
                    write_classes=write_classes,
                )
                failures = (
                    "platform_scope_contract: objective requires edits under platform/ (e.g. platform/inneros_core_runtime/...). "
                    + _quality_gate_failure_text(gate)
                )
                attempts.append(
                    {
                        "attempt": attempt,
                        "phase": "write",
                        "writes": writes,
                        "write_classes": write_classes,
                        "rejected_files": rejected_files,
                        "quality_gate": gate,
                        "error": failures,
                    }
                )
                continue
        diff_gate = _diff_risk_gate(worktree, files_touched, objective)
        if not diff_gate.get("ok"):
            gate = _quality_gate_guidance(
                repo=repo,
                product_root=product_root,
                rejected_files=rejected_files,
                write_classes=write_classes,
                diff_risks=list(diff_gate.get("risks") or []),
            )
            failures = _quality_gate_failure_text(gate)
            attempts.append(
                {
                    "attempt": attempt,
                    "phase": "diff_risk",
                    "writes": writes,
                    "write_classes": write_classes,
                    "rejected_files": rejected_files,
                    "quality_gate": gate,
                    "error": failures,
                }
            )
            continue

        _cleanup_generated_python_artifacts(worktree)
        checks: list[dict[str, Any]] = []
        if run_tests:
            _ensure_importable_test_packages(worktree, sorted(set(files_touched)))
            _set_worker_phase(task_id, "test", files_touched=sorted(set(files_touched)), test_status="running")
            for command in _test_commands_for_policy(repo, worktree, sorted(set(files_touched))):
                result = local_execution_plane.run_command_allowlisted(
                    repo=repo,
                    work_branch=branch,
                    command=command,
                    actor="dev_swarm",
                    task_id=task_id,
                    correlation_id=correlation_id,
                    timeout_seconds=420,
                    max_output_bytes=40000,
                )
                checks.append({"command": command, "result": result})
        failed = [check for check in checks if not _command_succeeded(check)]
        attempts.append({"attempt": attempt, "phase": "test", "writes": writes, "rejected_files": rejected_files, "checks": checks})
        final_checks = checks
        if failed:
            gate = _quality_gate_guidance(repo=repo, product_root=product_root, rejected_files=rejected_files, write_classes=write_classes, failed_checks=failed)
            failures = _quality_gate_failure_text(gate) + "\n" + "\n".join(str(check)[:4000] for check in failed)
            attempts[-1]["quality_gate"] = gate
            if any(((check.get("result") or {}).get("error") == "command_not_allowlisted") for check in failed):
                _set_worker_phase(task_id, "failed", test_status="failed", blocker="command_not_allowlisted_non_retryable")
                coordination_live.update_ops_task_state(
                    task_id,
                    "blocked",
                    actor="dev_swarm",
                    evidence={"blocker": "command_not_allowlisted_non_retryable", "source": EXECUTOR_VERSION},
                )
                break
            _set_worker_phase(task_id, "retry", test_status="failed", blocker="tests_failed_retrying")
            continue

        _cleanup_generated_python_artifacts(worktree)
        _set_worker_phase(task_id, "commit", test_status="PASS")
        commit = local_execution_plane.commit_branch(
            repo=repo,
            work_branch=branch,
            message=f"feat: implement {task_id}",
            actor="dev_swarm",
            task_id=task_id,
            correlation_id=correlation_id,
            idempotency_key=f"{EXECUTOR_VERSION}-commit-{task_id}",
        )
        if not commit.get("ok") or commit.get("idempotent"):
            failures = "feat commit failed or had no changes: " + str(commit)[:2500]
            _set_worker_phase(task_id, "retry", blocker="commit_failed_retrying")
            continue
        # The completion gate demands a top-level commit_sha, but commit_branch
        # reports the new HEAD as "head". Nothing promoted it, so a run that
        # committed its work still failed with "commit_sha required" and the
        # task was marked failed after doing everything right.
        _commit_sha = str((commit or {}).get("head") or (commit or {}).get("commit_sha") or "").strip()
        evidence = {
            "executor": EXECUTOR_VERSION,
            "outcome": "PASS",
            "attempts": attempts,
            "implementation_writes": sorted(set(files_touched)),
            "implementation_writes_product": _implementation_write_classes(repo, worktree, files_touched)["product"],
            "implementation_writes_diagnostic": _implementation_write_classes(repo, worktree, files_touched)["diagnostic"],
            "files_touched": sorted(set(files_touched)),
            "commands": final_checks,
            "local_model_ok": local_model_ok,
            "model_route": last_model_route,
            "commit": commit,
            "commit_sha": _commit_sha,
            "docs_only": False,
            "test_suite_skipped": False,
        }
        report = local_execution_plane.report_evidence(repo, branch, "dev_swarm", task_id, correlation_id, "PASS", evidence)
        pass_now = _now()
        db[WORKERS_COL].update_one({"task_id": task_id}, {"$set": {
            "status": "verification",
            "updated_at": pass_now,
            "executor": {
                "version": EXECUTOR_VERSION,
                "status": "executed",
                "phase": "verification",
                "outcome": "PASS",
                "attempt_count": attempt,
                "files_touched": sorted(set(files_touched)),
                "implementation_writes": sorted(set(files_touched)),
                "implementation_writes_product": _implementation_write_classes(repo, worktree, files_touched)["product"],
                "implementation_writes_diagnostic": _implementation_write_classes(repo, worktree, files_touched)["diagnostic"],
                "test_status": "PASS",
                "commit": commit,
                "commit_head": _commit_sha,
                "evidence": report,
            },
        }})
        _sync_ops_task_on_worker_pass(
            db,
            task_id=task_id,
            branch=branch,
            commit_sha=_commit_sha,
            files_touched=sorted(set(files_touched)),
            now_iso=pass_now,
        )
        pr_handoff: dict[str, Any] | None = None
        if bool((task or {}).get("auto_publish_draft_pr") or ((task or {}).get("payload") or {}).get("auto_publish_draft_pr")):
            pr_handoff = publish_worker_branch_for_review(
                task_id,
                create_draft_pr=True,
                dry_run=False,
                actor="dev_swarm",
                base_branch=str((task or {}).get("base_ref") or "main"),
            )
        coordination_live.heartbeat_ops_task(task_id, "dev_swarm", next_action="PASS: ready for Integration Guardian", blocker=None, files_touched=sorted(set(files_touched)))
        _publish_dev_swarm_event(
            "provider.evidence_recorded",
            task=task,
            worker=worker,
            task_id=task_id,
            repo=repo,
            status="PASS",
            payload={
                "outcome": "PASS",
                "branch": branch,
                "files_touched": sorted(set(files_touched)),
                "commit_head": (commit or {}).get("head"),
                "evidence_ok": bool(report.get("ok")) if isinstance(report, dict) else bool(report),
                "pr_handoff": pr_handoff,
            },
        )
        try:
            from raphiia_openai.notifications.ops_task_alerts import notify_dev_swarm_outcome

            notify_dev_swarm_outcome(
                task_id=task_id,
                repo=repo,
                branch=branch,
                outcome="PASS",
                files_touched=sorted(set(files_touched)),
                commit_head=str(commit.get("head") or ""),
            )
        except Exception:
            pass
        result_payload = {"ok": True, "task_id": task_id, "repo": repo, "branch": branch, "outcome": "PASS", "attempts": attempt, "implementation_writes": sorted(set(files_touched)), "implementation_writes_product": _implementation_write_classes(repo, worktree, files_touched)["product"], "files_touched": sorted(set(files_touched)), "commit_head": _commit_sha or commit.get("head"), "commands_ok": True, "local_model_ok": local_model_ok, "model_route": last_model_route}
        if pr_handoff is not None:
            result_payload["pr_handoff"] = pr_handoff
        return result_payload

    evidence = {
        "executor": EXECUTOR_VERSION,
        "outcome": "FAIL",
        "attempts": attempts,
        "max_model_output_attempts": MAX_MODEL_OUTPUT_ATTEMPTS,
        "implementation_writes": sorted(set(files_touched)),
        "implementation_writes_product": _implementation_write_classes(repo, worktree, files_touched)["product"],
        "implementation_writes_diagnostic": _implementation_write_classes(repo, worktree, files_touched)["diagnostic"],
        "files_touched": sorted(set(files_touched)),
        "commands": final_checks,
        "local_model_ok": local_model_ok,
        "model_route": last_model_route,
        "blocker": failures[:6000],
        "docs_only": False,
        "test_suite_skipped": False,
    }
    report = local_execution_plane.report_evidence(repo, branch, "dev_swarm", task_id, correlation_id, "FAIL", evidence)
    db[WORKERS_COL].update_one({"task_id": task_id}, {"$set": {
        "status": "blocked",
        "updated_at": _now(),
        "executor": {
            "version": EXECUTOR_VERSION,
            "status": "failed",
            "phase": "failed",
            "outcome": "FAIL",
            "attempt_count": len(attempts),
            "files_touched": sorted(set(files_touched)),
            "implementation_writes": sorted(set(files_touched)),
            "implementation_writes_product": _implementation_write_classes(repo, worktree, files_touched)["product"],
            "implementation_writes_diagnostic": _implementation_write_classes(repo, worktree, files_touched)["diagnostic"],
            "test_status": "FAIL",
            "blocker": failures[:6000],
            "evidence": report,
        },
    }})
    coordination_live.heartbeat_ops_task(task_id, "dev_swarm", next_action="Escalate after retry budget", blocker=failures[:1000] or f"{EXECUTOR_VERSION}_failed", files_touched=sorted(set(files_touched)))
    _publish_dev_swarm_event(
        "provider.evidence_recorded",
        task=task,
        worker=worker,
        task_id=task_id,
        repo=repo,
        status="FAIL",
        payload={
            "outcome": "FAIL",
            "branch": branch,
            "attempts": len(attempts),
            "files_touched": sorted(set(files_touched)),
            "error": failures[:1000],
            "evidence_ok": bool(report.get("ok")) if isinstance(report, dict) else bool(report),
        },
    )
    if str((_task_doc(task_id) or {}).get("status") or "").lower() == "in_progress":
        coordination_live.update_ops_task_state(
            task_id,
            "blocked",
            actor="dev_swarm",
            evidence={"blocker": (failures[:1000] or f"{EXECUTOR_VERSION}_failed"), "source": EXECUTOR_VERSION},
        )
    return {"ok": False, "task_id": task_id, "repo": repo, "branch": branch, "outcome": "FAIL", "attempts": len(attempts), "implementation_writes": sorted(set(files_touched)), "implementation_writes_product": _implementation_write_classes(repo, worktree, files_touched)["product"], "files_touched": sorted(set(files_touched)), "error": failures[:2000], "commands_ok": False, "local_model_ok": local_model_ok, "model_route": last_model_route}


def _task_base_ref(task: dict[str, Any] | None) -> str:
    if not task:
        return ""
    for key in ("base_ref", "base_branch", "source_branch", "canonical_base_ref"):
        value = str((task or {}).get(key) or "").strip()
        if value:
            return value
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    for key in ("base_ref", "base_branch", "source_branch", "canonical_base_ref"):
        value = str((payload or {}).get(key) or "").strip()
        if value:
            return value
    text = "\n".join([str(task.get("title") or ""), *[str(x) for x in task.get("checklist") or []]])
    patterns = [
        r"\bbase[_ -]?(?:ref|branch)\s*[:=]\s*([A-Za-z0-9_./-]+)",
        r"\bbranch\s+([A-Za-z0-9_./-]*local-agent/[A-Za-z0-9_./-]+)",
        r"\b(local-agent/[A-Za-z0-9_./-]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return match.group(1).strip("`'\".,; ")
    return ""


def _resolve_base_ref(source: Path, requested_base_ref: str) -> dict[str, Any]:
    requested = (requested_base_ref or "main").strip()
    explicit = bool(requested_base_ref)
    fetch_ref = requested
    if requested.startswith("origin/"):
        fetch_ref = requested.split("/", 1)[1]
    fetch = local_execution_plane._run(["git", "fetch", "origin", fetch_ref], source, timeout_seconds=180)
    candidates: list[str] = []
    if re.fullmatch(r"[a-fA-F0-9]{7,40}", requested):
        candidates.extend([requested])
    if requested in {"main", "origin/main"}:
        candidates.extend(["origin/main", "main"])
    else:
        candidates.extend([requested, f"origin/{fetch_ref}"])
        if not explicit:
            candidates.append("origin/main")
    attempts = []
    for candidate in [c for c in candidates if c]:
        res = local_execution_plane._run(["git", "rev-parse", "--verify", f"{candidate}^{{commit}}"], source, timeout_seconds=30)
        attempts.append({"candidate": candidate, "ok": bool(res.get("ok")), "stdout": (res.get("stdout") or "").strip(), "stderr": (res.get("stderr") or "")[-500:]})
        sha = (res.get("stdout") or "").strip()
        if res.get("ok") and sha:
            return {"ok": True, "requested_base_ref": requested, "explicit": explicit, "resolved_ref": candidate, "base_sha": sha, "fetch": fetch, "attempts": attempts}
    if explicit:
        return {"ok": False, "error": "explicit_base_ref_unresolved", "requested_base_ref": requested, "fetch": fetch, "attempts": attempts}
    head = local_execution_plane._run(["git", "rev-parse", "HEAD"], source, timeout_seconds=30)
    sha = (head.get("stdout") or "").strip()
    return {"ok": bool(sha), "requested_base_ref": requested, "explicit": explicit, "resolved_ref": "HEAD", "base_sha": sha, "fetch": fetch, "attempts": attempts, "head": head}


def _fanout_base_snapshot(repo: str, base_ref: str = "") -> dict[str, Any]:
    policy = local_execution_plane.repo_policy_status(repo)
    if not policy.get("ok"):
        return {"ok": False, "error": "repo_policy_failed", "policy": policy}
    conf = policy.get("policy") or {}
    source = Path(str(conf.get("source_path") or "")).expanduser()
    if not (source / ".git").exists():
        prepared = local_execution_plane.prepare_repo(
            repo=repo,
            base_ref="main",
            actor="dev_swarm",
            task_id=f"prepare_{re.sub(r'[^A-Za-z0-9_.-]+', '_', repo)}",
            correlation_id=f"fanout-prepare-{re.sub(r'[^A-Za-z0-9_.-]+', '_', repo)}",
            idempotency_key=f"fanout-prepare-{repo}",
            remote_url=str(conf.get("remote_url") or f"https://github.com/{repo}.git"),
        )
        if not prepared.get("ok"):
            return {"ok": False, "error": "source_repo_prepare_failed", "source_path": str(source), "prepare": prepared}
    if (source / "package.json").exists():
        conf["profile"] = "node-tests"
    resolved = _resolve_base_ref(source, base_ref)
    if not resolved.get("ok"):
        return {"ok": False, "error": "base_ref_failed", "repo": repo, "source_path": str(source), "base_ref": base_ref or "main", "base_resolution": resolved}
    base_sha = str(resolved.get("base_sha") or "").strip()
    return {
        "ok": bool(base_sha),
        "repo": repo,
        "source_path": str(source),
        "worktrees_path": conf.get("worktrees_path"),
        "profile": conf.get("profile"),
        "allowed_paths": conf.get("allowed_paths"),
        "package_roots": conf.get("package_roots") or [],
        "product_root": (conf.get("package_roots") or [""])[0],
        "fetch_once": resolved.get("fetch"),
        "requested_base_ref": resolved.get("requested_base_ref"),
        "resolved_base_ref": resolved.get("resolved_ref"),
        "base_ref_explicit": resolved.get("explicit"),
        "base_resolution": resolved,
        "base_sha": base_sha,
    }


def _fanout_create_worktree_from_base(
    *,
    repo: str,
    branch: str,
    base_sha: str,
    task_id: str,
    correlation_id: str,
    objective: str,
    base_snapshot: dict[str, Any],
    reuse_existing_branch: bool = False,
) -> dict[str, Any]:
    source = Path(str(base_snapshot.get("source_path") or "")).expanduser()
    worktrees = Path(str(base_snapshot.get("worktrees_path") or "")).expanduser()
    branch_slug = re.sub(r"[^A-Za-z0-9_.-]+", "__", branch)
    worktree = worktrees / branch_slug
    plan = {
        "repo": repo,
        "objective": objective,
        "base_branch": base_sha,
        "base_sha": base_sha,
        "requested_base_ref": base_snapshot.get("requested_base_ref") or "main",
        "resolved_base_ref": base_snapshot.get("resolved_base_ref") or base_sha,
        "base_ref_explicit": bool(base_snapshot.get("base_ref_explicit")),
        "work_branch": branch,
        "reuse_existing_branch": bool(reuse_existing_branch),
        "actor": "dev_swarm",
        "task_id": task_id,
        "correlation_id": correlation_id,
        "profile": base_snapshot.get("profile"),
        "allowed_paths": base_snapshot.get("allowed_paths"),
        "package_roots": base_snapshot.get("package_roots") or [],
        "product_root": base_snapshot.get("product_root") or "",
        "path_contract": {
            "scope": "product_root" if base_snapshot.get("product_root") else "repo_root",
            "product_root": base_snapshot.get("product_root") or "",
            "model_may_return_product_relative_paths": bool(base_snapshot.get("product_root")),
            "denied": ["absolute_paths", "path_traversal", "sibling_services", "repo_root_src_when_product_scoped"],
        },
        "source_path": str(source),
        "admin_scope_required": False,
        "required_scope": "ralfia:agents",
        "fanout_base_once": True,
    }
    worktree.parent.mkdir(parents=True, exist_ok=True)
    if worktree.exists():
        status = local_execution_plane._run(["git", "status", "--short", "--branch"], worktree, timeout_seconds=30)
        head = local_execution_plane._run(["git", "rev-parse", "HEAD"], worktree, timeout_seconds=30)
        head_sha = str(head.get("stdout") or "").strip()
        cur_branch = str(
            local_execution_plane._run(["git", "rev-parse", "--abbrev-ref", "HEAD"], worktree, timeout_seconds=30).get("stdout")
            or ""
        ).strip()
        if reuse_existing_branch and cur_branch == branch and head_sha:
            worktree_result = {
                "ok": True,
                "idempotent": True,
                "reused_branch": True,
                "repo": repo,
                "base_sha": head_sha,
                "requested_base_ref": base_snapshot.get("requested_base_ref"),
                "resolved_base_ref": branch,
                "work_branch": branch,
                "worktree": str(worktree),
                "status": status,
            }
        elif head_sha and base_sha and head_sha != base_sha:
            worktree_result = {
                "ok": False,
                "error": "worktree_base_sha_mismatch",
                "repo": repo,
                "base_sha": base_sha,
                "worktree_head": head_sha,
                "requested_base_ref": base_snapshot.get("requested_base_ref"),
                "resolved_base_ref": base_snapshot.get("resolved_base_ref"),
                "work_branch": branch,
                "worktree": str(worktree),
                "status": status,
            }
        else:
            worktree_result = {"ok": True, "idempotent": True, "repo": repo, "base_sha": base_sha, "requested_base_ref": base_snapshot.get("requested_base_ref"), "resolved_base_ref": base_snapshot.get("resolved_base_ref"), "work_branch": branch, "worktree": str(worktree), "status": status}
    else:
        branch_exists = False
        if reuse_existing_branch:
            ref_check = local_execution_plane._run(
                ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
                source,
                timeout_seconds=30,
            )
            branch_exists = bool(ref_check.get("ok"))
        if reuse_existing_branch and branch_exists:
            result = local_execution_plane._run(["git", "worktree", "add", str(worktree), branch], source, timeout_seconds=120)
            worktree_result = {"ok": result.get("ok"), "reused_branch": True, "repo": repo, "base_sha": base_sha, "work_branch": branch, "worktree": str(worktree), "result": result}
        else:
            result = local_execution_plane._run(["git", "worktree", "add", "-b", branch, str(worktree), base_sha], source, timeout_seconds=120)
            worktree_result = {"ok": result.get("ok"), "repo": repo, "base_sha": base_sha, "work_branch": branch, "worktree": str(worktree), "result": result}
    evidence = {
        "launcher": "fanout_base_once",
        "fail_closed_base_sha": True,
        "objective": objective,
        "base_sha": base_sha,
        "requested_base_ref": base_snapshot.get("requested_base_ref") or "main",
        "resolved_base_ref": base_snapshot.get("resolved_base_ref") or base_sha,
        "base_ref_explicit": bool(base_snapshot.get("base_ref_explicit")),
        "worktree_ok": bool(worktree_result.get("ok")),
        "worktree_error": worktree_result.get("error"),
        "work_branch": branch,
        "source_path": str(source),
    }
    report = local_execution_plane.report_evidence(repo, branch, "dev_swarm", task_id, correlation_id, "launched" if worktree_result.get("ok") else "launch_failed", evidence)
    return {"ok": bool(worktree_result.get("ok")), "capability": "dev_swarm_scope", "plan": plan, "prepared": base_snapshot, "worktree": worktree_result, "evidence": report}


def _active_worker_for_task(task_id: str) -> dict[str, Any] | None:
    worker = _db()[WORKERS_COL].find_one({"task_id": task_id, **_active_worker_query()}, {"_id": 0})
    return dict(worker) if worker else None


def _fanout_execute_one(repo: str, task_id: str, base_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    existing_worker = _active_worker_for_task(task_id)
    if existing_worker:
        return {
            "ok": True,
            "task_id": task_id,
            "repo": existing_worker.get("repo") or repo,
            "branch": existing_worker.get("branch"),
            "outcome": "ALREADY_RUNNING",
            "worker_id": existing_worker.get("worker_id"),
            "executor": existing_worker.get("executor"),
            "worktree": _worker_worktree(existing_worker),
        }
    task = _task_doc(task_id)
    if not task:
        return {"ok": False, "task_id": task_id, "error": "task_not_found"}
    if task.get("do_not_auto_dispatch") is True:
        return {"ok": False, "task_id": task_id, "outcome": "SKIPPED", "error": "do_not_auto_dispatch"}
    if _dev_swarm_dispatch_budget_exhausted(task):
        return {"ok": False, "task_id": task_id, "outcome": "SKIPPED", "error": "dev_swarm_dispatch_budget_exhausted"}
    ops_status = str(task.get("status") or "").lower()
    if ops_status in OPS_TERMINAL_STATUSES and not _ops_auto_retry_allowed(task):
        blocker = str(task.get("blocker") or task.get("dev_swarm_last_skip_reason") or ops_status)
        db = _db()
        db[WORKERS_COL].update_one(
            {"task_id": task_id, "status": {"$in": ["starting", "running", "verification"]}},
            {
                "$set": {
                    "status": "blocked",
                    "blocker": f"ops_{ops_status}:{blocker[:200]}",
                    "slot_reclaimed_at": _now(),
                    "executor.status": "blocked",
                    "executor.phase": "ops_not_runnable",
                    "executor.blocker": blocker[:200],
                    "executor.updated_at": _now(),
                    "updated_at": _now(),
                }
            },
        )
        return {
            "ok": False,
            "task_id": task_id,
            "outcome": "SKIPPED",
            "error": f"ops_status_{ops_status}_no_auto_retry",
            "blocker": blocker,
        }
    objective = f"{task.get('title') or task_id}\n\n" + "\n".join(str(x) for x in task.get("checklist") or [])
    correlation_id = str(task.get("correlation_id") or f"fanout-{task_id}")
    shared_target_branch = _task_target_branch(task)
    branch = shared_target_branch or f"local-agent/{task_id}-{secrets.token_hex(3)}"

    # Claim task if still proposed.
    if str(task.get("status") or "").lower() == "proposed":
        coordination_live.update_ops_task_state(task_id, "accepted", actor="dev_swarm")
        coordination_live.update_ops_task_state(task_id, "in_progress", actor="dev_swarm")

    explicit_base_ref = _task_base_ref(task)
    if explicit_base_ref or not base_snapshot:
        base_snapshot = _fanout_base_snapshot(repo, base_ref=explicit_base_ref)
    if not base_snapshot.get("ok"):
        failed = _fail_worker_early(task_id, "base_snapshot_failed")
        return {**failed, "branch": branch, "base_snapshot": base_snapshot}
    launch = _fanout_create_worktree_from_base(
        repo=repo,
        objective=objective[:5000],
        branch=branch,
        base_sha=str(base_snapshot.get("base_sha")),
        task_id=task_id,
        correlation_id=correlation_id,
        base_snapshot=base_snapshot,
        reuse_existing_branch=bool(shared_target_branch),
    )
    if not launch.get("ok"):
        failed = _fail_worker_early(task_id, "launch_failed")
        return {**failed, "branch": branch, "launch": launch}
    worktree_raw = ((launch.get("worktree") or {}).get("worktree") if isinstance(launch.get("worktree"), dict) else None)
    if not worktree_raw:
        return _fail_worker_early(task_id, "worktree_missing")
    worktree = Path(worktree_raw)

    worker = {
        "worker_id": f"worker_{secrets.token_hex(6)}",
        "task_id": task_id,
        "repo": repo,
        "branch": branch,
        "node": "amd",
        "status": "running",
        "launch": launch,
        "created_at": _now(),
        "updated_at": _now(),
        "last_heartbeat_at": _now(),
        "executor": {"version": EXECUTOR_VERSION, "status": "running", "phase": "queued"},
    }
    db = _db()
    db[WORKERS_COL].update_one({"task_id": task_id}, {"$set": worker}, upsert=True)
    coordination_liveness.acquire_task_lease(
        task_id,
        str(worker.get("worker_id") or task_id),
        "dev_swarm",
        repo=repo,
    )
    db[coordination_live.OPS_TASKS_COL].update_one(
        {"task_id": task_id},
        {
            "$set": {
                "status": "in_progress",
                "owner": "dev_swarm",
                "work_branch": branch,
                "dev_swarm_worker_id": worker.get("worker_id"),
                "dev_swarm_worker_started_at": _now(),
                "evidence.phase": "worker_running",
                "evidence.work_branch": branch,
                "updated_at": _now(),
            }
        },
    )
    _publish_dev_swarm_event(
        "provider.dispatched",
        task=task,
        worker=worker,
        task_id=task_id,
        repo=repo,
        status="running",
        payload={"branch": branch, "worktree": worktree_raw, "node": "amd", "executor_version": EXECUTOR_VERSION},
    )
    return _execute_existing_worker_generic(worker, run_tests=True)


def execute_ad_hoc_objective(
    repo: str,
    task_id: str,
    objective: str,
    correlation_id: str,
    preferred_branch: str | None = None,
    base_ref: str | None = None,
    entrypoint: str = "ad_hoc",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Execute a single owner-approved objective through the canonical control plane."""
    repo = str(repo or "").strip()
    task_id = str(task_id or "").strip()
    objective = str(objective or "").strip()
    if not repo or "/" not in repo:
        return {"ok": False, "error": "repo_must_be_owner_name"}
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    if not objective:
        return {"ok": False, "error": "objective_required"}
    policy = local_execution_plane.repo_policy_status(repo)
    if not policy.get("ok") or policy.get("write_scope") in {"none", "read_only"}:
        return {"ok": False, "error": "repo_not_write_authorized", "policy": policy}
    branch = preferred_branch or f"local-agent/{task_id}-{secrets.token_hex(3)}"
    if dry_run:
        return {"ok": True, "dry_run": True, "executor_version": EXECUTOR_VERSION, "repo": repo, "task_id": task_id, "branch": branch}
    existing_worker = _active_worker_for_task(task_id)
    if existing_worker:
        return {
            "ok": True,
            "executor_version": EXECUTOR_VERSION,
            "repo": existing_worker.get("repo") or repo,
            "task_id": task_id,
            "branch": existing_worker.get("branch"),
            "outcome": "ALREADY_RUNNING",
            "worker": existing_worker,
        }
    base_snapshot = _fanout_base_snapshot(repo, base_ref=base_ref or "")
    if not base_snapshot.get("ok"):
        return {"ok": False, "task_id": task_id, "branch": branch, "error": "base_snapshot_failed", "base_snapshot": base_snapshot}
    launch = _fanout_create_worktree_from_base(
        repo=repo,
        objective=objective[:7000],
        branch=branch,
        base_sha=str(base_snapshot.get("base_sha")),
        task_id=task_id,
        correlation_id=correlation_id,
        base_snapshot=base_snapshot,
    )
    if not launch.get("ok"):
        return {"ok": False, "task_id": task_id, "branch": branch, "error": "launch_failed", "launch": launch}
    worker = {
        "worker_id": f"worker_{task_id}",
        "task_id": task_id,
        "repo": repo,
        "branch": branch,
        "node": "amd",
        "status": "running",
        "launch": launch,
        "entrypoint": entrypoint,
        "owner": "dev_swarm",
        "created_at": _now(),
        "updated_at": _now(),
        "last_heartbeat_at": _now(),
        "owner": "dev_swarm",
        "executor": {"version": EXECUTOR_VERSION, "status": "running", "phase": "queued", "last_progress_at": _now()},
    }
    _db()[WORKERS_COL].update_one({"task_id": task_id}, {"$set": worker}, upsert=True)
    _publish_dev_swarm_event(
        "provider.dispatched",
        worker=worker,
        task_id=task_id,
        repo=repo,
        status="running",
        payload={"branch": branch, "entrypoint": entrypoint, "node": "amd", "executor_version": EXECUTOR_VERSION},
    )
    executor = _execute_existing_worker_generic(worker, run_tests=True)
    saved_worker = _db()[WORKERS_COL].find_one({"task_id": task_id}, {"_id": 0})
    return {
        "ok": bool(executor.get("ok")),
        "executor_version": EXECUTOR_VERSION,
        "repo": repo,
        "task_id": task_id,
        "branch": branch,
        "base_sha": base_snapshot.get("base_sha"),
        "requested_base_ref": base_snapshot.get("requested_base_ref"),
        "resolved_base_ref": base_snapshot.get("resolved_base_ref"),
        "fetch_once_ok": bool((base_snapshot.get("fetch_once") or {}).get("ok")),
        "launch": launch,
        "executor": executor,
        "worker": saved_worker,
    }


def fanout_execute(repo: str, task_ids: list[str], concurrency: int = 6, dry_run: bool = False) -> dict[str, Any]:
    """Execute multiple development tasks concurrently on isolated worktrees.

    This is project-agnostic: repo policy + explicit task IDs are the only routing inputs.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    repo = str(repo or "").strip()
    if not repo or "/" not in repo:
        return {"ok": False, "error": "repo_must_be_owner_name"}
    policy = local_execution_plane.repo_policy_status(repo)
    if not policy.get("ok") or policy.get("write_scope") in {"none", "read_only"}:
        return {"ok": False, "error": "repo_not_write_authorized", "policy": policy}
    ids = [str(x).strip() for x in task_ids if str(x).strip()]
    if not ids:
        return {"ok": False, "error": "task_ids_required"}
    capacity = capacity_status()
    recommended = int((capacity.get("recommendation") or {}).get("recommended_concurrency_total") or DEFAULT_MAX_CONCURRENT)
    max_workers = max(1, min(int(concurrency or 1), recommended or 1, 12, len(ids)))
    admitted_ids = ids[:max_workers]
    queued_ids = ids[max_workers:]
    if dry_run:
        return {"ok": True, "dry_run": True, "repo": repo, "task_ids": ids, "admitted_task_ids": admitted_ids, "queued_task_ids": queued_ids, "concurrency": max_workers, "capacity": capacity}

    scheduler_start(max_concurrent=max_workers, dry_run=False)
    started_at = _now()
    base_snapshot = _fanout_base_snapshot(repo)
    if not base_snapshot.get("ok"):
        return {
            "ok": False,
            "executor_version": EXECUTOR_VERSION,
            "repo": repo,
            "concurrency": max_workers,
            "started_at": started_at,
            "finished_at": _now(),
            "error": "base_snapshot_failed",
            "base_snapshot": base_snapshot,
        }
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="inneros-dev") as pool:
        futures = {pool.submit(_fanout_execute_one, repo, task_id, base_snapshot): task_id for task_id in admitted_ids}
        for future in as_completed(futures):
            task_id = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                results.append({"ok": False, "task_id": task_id, "outcome": "ERROR", "error": str(exc)})
    passed = sum(1 for r in results if r.get("ok") and r.get("outcome") == "PASS")
    return {
        "ok": passed == len(admitted_ids),
        "executor_version": EXECUTOR_VERSION,
        "repo": repo,
        "concurrency": max_workers,
        "capacity": capacity,
        "base_sha": base_snapshot.get("base_sha"),
        "requested_base_ref": base_snapshot.get("requested_base_ref"),
        "resolved_base_ref": base_snapshot.get("resolved_base_ref"),
        "fetch_once_ok": bool((base_snapshot.get("fetch_once") or {}).get("ok")),
        "started_at": started_at,
        "finished_at": _now(),
        "passed": passed,
        "admitted": len(admitted_ids),
        "queued": len(queued_ids),
        "queued_task_ids": queued_ids,
        "total": len(ids),
        "results": sorted(results, key=lambda r: r.get("task_id", "")),
    }


def platform_guard_regressions() -> dict[str, Any]:
    """Read/write-safe platform checks for the Dev Swarm guardrails."""
    results: dict[str, Any] = {"executor_version": EXECUTOR_VERSION}
    with tempfile.TemporaryDirectory(prefix="inneros-dev-swarm-regression-") as tmp:
        worktree = Path(tmp)
        product = worktree / "services" / "femar-mvp-core"
        (product / "src" / "app" / "api" / "schedules").mkdir(parents=True, exist_ok=True)
        (product / "src" / "lib" / "auth").mkdir(parents=True, exist_ok=True)
        (product / "src" / "app" / "api" / "schedules" / "route.ts").write_text("export const runtime = 'nodejs';\n", encoding="utf-8")
        (product / "src" / "lib" / "auth" / "server.ts").write_text("export function requireSession() { return { tenantId: 'pcdoctor' }; }\n", encoding="utf-8")
        (product / "package.json").write_text(
            json.dumps({"name": "femar-mvp-core", "dependencies": {"next": "^15.0.0", "firebase-admin": "^12.0.0"}, "devDependencies": {"jest": "^29.0.0"}, "scripts": {"test": "jest"}}, indent=2),
            encoding="utf-8",
        )
        contract_only = [
            "services/femar-mvp-core/src/inneros_dev_swarm/ops_x_contract.ts",
            "services/femar-mvp-core/src/inneros_dev_swarm/ops_x_contract.test.ts",
        ]
        real_write = ["services/femar-mvp-core/src/app/api/schedules/route.ts"]
        contract_classes = _implementation_write_classes("Rafa-Innerchispa/innerspark-workforce-ai", worktree, contract_only)
        real_classes = _implementation_write_classes("Rafa-Innerchispa/innerspark-workforce-ai", worktree, real_write)
        context = _repo_architecture_context(
            "Rafa-Innerchispa/innerspark-workforce-ai",
            worktree,
            "Fix schedules auth using requireSession requireAnyRole Firebase Next.js. Do not create Express routes.",
            max_chars=4000,
        )
        violations = _content_dependency_violations(
            worktree,
            "services/femar-mvp-core",
            "services/femar-mvp-core/src/app/api/schedules/route.ts",
            'import express from "express"; import mongoose from "mongoose"; export const x = 1;',
        )
        results["product_contract_only_not_pass"] = {
            "ok": not contract_classes["product"] and bool(contract_classes["diagnostic"]),
            "implementation_writes_product": contract_classes["product"],
            "implementation_writes_diagnostic": contract_classes["diagnostic"],
        }
        results["product_real_write_can_pass_gate"] = {
            "ok": bool(real_classes["product"]),
            "implementation_writes_product": real_classes["product"],
        }
        results["context_quality_guard"] = {
            "ok": "next" in context.lower() and "firebase" in context.lower() and "src/app/api/schedules/route.ts" in context and {"express", "mongoose"}.issubset(set(violations)),
            "context_preview": context[:1000],
            "undeclared_dependency_violations": violations,
        }
    base = _fanout_base_snapshot("Rafa-Innerchispa/innerspark-workforce-ai", base_ref="local-agent/chatgpt-workforce-real-auth-20260824")
    canonical_files = {}
    if base.get("ok"):
        source = Path(str(base.get("source_path") or "")).expanduser()
        sha = str(base.get("base_sha") or "")
        for rel in ("services/femar-mvp-core/src/app/api/schedules/route.ts", "services/femar-mvp-core/src/lib/auth/server.ts"):
            check = local_execution_plane._run(["git", "cat-file", "-e", f"{sha}:{rel}"], source, timeout_seconds=30)
            canonical_files[rel] = bool(check.get("ok"))
    results["explicit_base_ref_resolution"] = {
        "ok": bool(base.get("ok")) and all(canonical_files.values()),
        "requested_base_ref": base.get("requested_base_ref"),
        "resolved_base_ref": base.get("resolved_base_ref"),
        "base_sha": base.get("base_sha"),
        "canonical_files": canonical_files,
        "base_error": base.get("error"),
    }
    inneros_task = {
        "task_id": "regression_new_inneros_repo_inference",
        "status": "proposed",
        "assignee": "codex",
        "priority": "p0",
        "correlation_id": "devswarm-repo-inference-regression",
        "related_project": "InnerOS platform",
        "title": "Repair InnerOS Dev Swarm scheduler",
        "checklist": ["Resource Fabric local execution runtime repair"],
    }
    email_task = {
        "task_id": "regression_email_not_dev",
        "status": "proposed",
        "assignee": "codex",
        "priority": "p0",
        "title": "Email invoice and WhatsApp follow-up",
        "checklist": ["Operational mailbox task without code repo"],
    }
    workforce_task = {
        "task_id": "regression_workforce_no_repo",
        "status": "proposed",
        "assignee": "codex",
        "priority": "p0",
        "title": "Fix workforce.pcdoctor.ai FEMAR schedules",
        "checklist": ["Product repair must provide explicit repo"],
    }
    inneros_ok, inneros_reason, inneros_repo = _eligible_reason(inneros_task)
    email_ok, email_reason, email_repo = _eligible_reason(email_task)
    workforce_ok, workforce_reason, workforce_repo = _eligible_reason(workforce_task)
    results["repo_inference_guard"] = {
        "ok": inneros_ok and inneros_repo == SAFE_INNEROS_REPO and not email_ok and email_reason == "non_development_ops_filtered" and not workforce_ok and workforce_reason == "repo_not_inferred",
        "inneros": {"ok": inneros_ok, "reason": inneros_reason, "repo": inneros_repo},
        "email": {"ok": email_ok, "reason": email_reason, "repo": email_repo},
        "workforce": {"ok": workforce_ok, "reason": workforce_reason, "repo": workforce_repo},
    }
    results["ok"] = all(bool(v.get("ok")) for k, v in results.items() if isinstance(v, dict) and k != "base_error")
    return results


def task_executability_preflight(task: dict[str, Any]) -> dict[str, Any]:
    """Execute preflight checks using exact scheduler admission rules."""
    ok, reason, repo = _eligible_reason(task)
    blockers: list[str] = []
    if not ok:
        blockers.append(reason)
    lane = _execution_lane_for_task(task) or (LOCAL_DEV_SWARM_LANE if ok else str(task.get("execution_lane") or ""))
    base_ref = str(task.get("base_ref") or "main").strip()
    task_class = str(task.get("task_class") or "coding").strip()
    runtime_profile = str(task.get("runtime_profile") or "").strip()
    if not runtime_profile and repo:
        try:
            conf = local_execution_plane._repo_config(repo)
            runtime_profile = conf.get("profile") or "python-tests"
        except Exception:
            runtime_profile = "python-tests"
    execution_policy = str(task.get("execution_policy") or "local-first-no-external-spend").strip()
    return {
        "ok": ok,
        "executable": ok,
        "reason": reason,
        "repo": repo,
        "blockers": blockers,
        "resolved_binding": {
            "repo": repo,
            "base_ref": base_ref,
            "task_class": task_class,
            "execution_lane": lane,
            "runtime_profile": runtime_profile or "python-tests",
            "execution_policy": execution_policy,
        },
    }


def _allowed_product_roots_for_guidance(repo: str, product_root: str) -> list[str]:
    """Extract real product-code roots from repo profile allowed_paths (excluding tests/docs/files)."""
    try:
        profile = local_execution_plane._repo_config(repo) or {}
    except Exception:
        profile = {}
    raw_allowed = profile.get("allowed_paths") if isinstance(profile, dict) else None
    if not isinstance(raw_allowed, list):
        return []
    excluded_leaf_names = {"tests", "test", "__tests__", "docs", "scripts"}
    roots: list[str] = []
    seen: set[str] = set()
    scoped_prefix = f"{product_root.strip('/')}/" if str(product_root or "").strip("/") else ""
    for raw in raw_allowed:
        cleaned = str(raw or "").replace("\\", "/").strip("/")
        if not cleaned or cleaned in seen:
            continue
        leaf = cleaned.split("/")[-1].lower()
        if leaf in excluded_leaf_names or "." in leaf:
            continue
        if scoped_prefix and cleaned != product_root.strip("/") and not cleaned.startswith(scoped_prefix):
            continue
        seen.add(cleaned)
        roots.append(cleaned)
    return roots


def _task_target_branch(task: dict[str, Any]) -> str | None:
    """Return a validated shared work branch for chained subtasks, or None."""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    raw = str(task.get("target_branch") or payload.get("target_branch") or "").strip()
    if not raw:
        return None
    try:
        return local_execution_plane._validate_branch(raw, require_work_branch=True)
    except Exception:
        return None


def _task_dependency_id(task: dict[str, Any]) -> str | None:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    raw = str(task.get("depends_on_task_id") or payload.get("depends_on_task_id") or "").strip()
    return raw or None


def _task_dependency_satisfied(dep_task_id: str) -> bool:
    """Return True only when the prerequisite subtask has completed or passed with a commit."""
    if not dep_task_id:
        return True
    try:
        db = _db()
        dep_task = db[coordination_live.OPS_TASKS_COL].find_one({"task_id": dep_task_id}, {"_id": 0}) or {}
        dep_status = str(dep_task.get("status") or "").lower()
        if dep_status == "completed":
            return True
        if str(dep_task.get("dev_swarm_last_outcome") or "").upper() == "PASS" and str(
            dep_task.get("commit_head") or dep_task.get("dev_swarm_last_commit") or ""
        ).strip():
            return True
        dep_worker = db[WORKERS_COL].find_one({"task_id": dep_task_id}, {"_id": 0}) or {}
        ex = dep_worker.get("executor") if isinstance(dep_worker.get("executor"), dict) else {}
        if str(ex.get("outcome") or "").upper() == "PASS":
            commit = ex.get("commit") if isinstance(ex.get("commit"), dict) else {}
            if str(ex.get("commit_head") or commit.get("head") or "").strip():
                return True
        return False
    except Exception:
        return False


def _sync_ops_task_on_worker_pass(
    db: Any,
    *,
    task_id: str,
    branch: str,
    commit_sha: str,
    files_touched: list[str],
    now_iso: str,
) -> None:
    """Persist verified work_branch/commit_head to ops_task and heal stale mid-run reconciler clobbers."""
    if not task_id:
        return
    ops_col = db[coordination_live.OPS_TASKS_COL]
    current = ops_col.find_one(
        {"task_id": task_id},
        {"_id": 0, "status": 1, "dev_swarm_last_skip_reason": 1},
    ) or {}
    set_fields: dict[str, Any] = {
        "work_branch": branch,
        "commit_head": commit_sha,
        "dev_swarm_last_outcome": "PASS",
        "dev_swarm_last_commit": commit_sha,
        "dev_swarm_last_branch": branch,
        "dev_swarm_last_pass_at": now_iso,
        "files_touched": list(files_touched),
        "dev_swarm_retry_requested": False,
        "evidence.phase": "verification",
        "evidence.work_branch": branch,
        "evidence.commit_sha": commit_sha,
        "updated_at": now_iso,
        "updated_by": "dev_swarm",
    }
    unset_fields: dict[str, Any] = {}
    cur_status = str(current.get("status") or "").lower()
    skip_reason = str(current.get("dev_swarm_last_skip_reason") or "")
    if cur_status == "blocked" and any(
        skip_reason.startswith(f"invalid_dev_swarm_route:{r}") for r in _IN_FLIGHT_NON_INVALID_REASONS
    ):
        set_fields["status"] = "in_progress"
        unset_fields = {
            "blocker": "",
            "dev_swarm_last_skip_reason": "",
            "dev_swarm_last_skip_at": "",
        }
    update_doc: dict[str, Any] = {"$set": set_fields}
    if unset_fields:
        update_doc["$unset"] = unset_fields
    ops_col.update_one({"task_id": task_id}, update_doc)


def plan_atomic_subtasks(
    *,
    parent_task_id: str,
    repo: str,
    slices: list[dict[str, Any]],
    target_branch: str | None = None,
    base_ref: str = "main",
    project_id: str | None = None,
    auto_publish_draft_pr: bool = False,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Decompose an epic into ordered 1-2 file Dev Swarm subtasks sharing one validated work branch."""
    parent_id = str(parent_task_id or "").strip()
    repo_clean = str(repo or "").strip()
    if not parent_id:
        return {"ok": False, "error": "parent_task_id_required"}
    if not repo_clean or "/" not in repo_clean:
        return {"ok": False, "error": "repo_must_be_owner_name"}
    if not isinstance(slices, list) or not slices:
        return {"ok": False, "error": "slices_required"}
    policy = local_execution_plane.repo_policy_status(repo_clean)
    if not policy.get("ok") or policy.get("write_scope") in {"none", "read_only"}:
        return {"ok": False, "error": "repo_not_write_authorized", "policy": policy}
    safe_parent = re.sub(r"[^A-Za-z0-9_.-]+", "-", parent_id).strip("-")[:48] or "epic"
    raw_branch = str(target_branch or f"local-agent/{safe_parent}-chain").strip()
    try:
        validated_branch = local_execution_plane._validate_branch(raw_branch, require_work_branch=True)
    except Exception as exc:
        return {"ok": False, "error": f"invalid_target_branch:{exc}"}

    planned: list[dict[str, Any]] = []
    prev_ref: str | None = None
    total = len(slices)
    for idx, raw_slice in enumerate(slices, start=1):
        if not isinstance(raw_slice, dict):
            return {"ok": False, "error": f"slice_{idx}_must_be_dict"}
        title = str(raw_slice.get("title") or "").strip()
        checklist = [str(item).strip() for item in (raw_slice.get("checklist") or []) if str(item).strip()]
        if not title or not checklist:
            return {"ok": False, "error": f"slice_{idx}_title_and_checklist_required"}
        target_files = [str(p).strip() for p in (raw_slice.get("target_files") or []) if str(p).strip()]
        if len(target_files) > MODEL_OUTPUT_MAX_FILES:
            return {
                "ok": False,
                "error": f"slice_{idx}_exceeds_max_files:{len(target_files)}>{MODEL_OUTPUT_MAX_FILES}",
            }
        is_last = idx == total
        spec: dict[str, Any] = {
            "sequence_index": idx,
            "sequence_total": total,
            "parent_task_id": parent_id,
            "repo": repo_clean,
            "base_ref": str(base_ref or "main").strip(),
            "target_branch": validated_branch,
            "depends_on_task_id": prev_ref,
            "title": title,
            "checklist": checklist,
            "target_files": target_files,
            "assignee": "dev_swarm",
            "owner": "dev_swarm",
            "task_class": "coding",
            "execution_lane": LOCAL_DEV_SWARM_LANE,
            "project_id": project_id,
            "auto_publish_draft_pr": bool(auto_publish_draft_pr and is_last),
        }
        if dry_run:
            planned_id = f"{parent_id}_slice_{idx}"
            spec["planned_id"] = planned_id
            planned.append(spec)
            prev_ref = planned_id
            continue

        created = coordination_live.create_ops_task(
            assignee="dev_swarm",
            title=title,
            checklist=checklist,
            repo=repo_clean,
            base_ref=str(base_ref or "main").strip(),
            project_id=project_id,
            task_class="coding",
            execution_lane=LOCAL_DEV_SWARM_LANE,
            correlation_id=parent_id,
            payload={
                "parent_task_id": parent_id,
                "sequence_index": idx,
                "sequence_total": total,
                "target_branch": validated_branch,
                "depends_on_task_id": prev_ref,
                "target_files": target_files,
                "auto_publish_draft_pr": bool(auto_publish_draft_pr and is_last),
                "execution_node": "amd",
            },
        )
        if not created.get("ok"):
            return {
                "ok": False,
                "error": f"slice_{idx}_create_failed",
                "details": created,
                "created_so_far": planned,
                "target_branch": validated_branch,
            }
        child_id = str(created.get("task_id") or "")
        _db()[coordination_live.OPS_TASKS_COL].update_one(
            {"task_id": child_id},
            {
                "$set": {
                    "parent_task_id": parent_id,
                    "sequence_index": idx,
                    "sequence_total": total,
                    "target_branch": validated_branch,
                    "depends_on_task_id": prev_ref,
                    "auto_publish_draft_pr": bool(auto_publish_draft_pr and is_last),
                    "do_not_auto_dispatch": False,
                }
            },
        )
        spec["task_id"] = child_id
        planned.append(spec)
        prev_ref = child_id

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "parent_task_id": parent_id,
        "repo": repo_clean,
        "target_branch": validated_branch,
        "count": len(planned),
        "subtasks": planned,
    }


def publish_worker_branch_for_review(
    task_id: str,
    *,
    remote: str = "origin",
    create_draft_pr: bool = True,
    dry_run: bool = True,
    actor: str = "dev_swarm",
    base_branch: str = "main",
) -> dict[str, Any]:
    """Governed, fail-closed push + idempotent Draft PR handoff for a verified PASS Dev Swarm worker."""
    tid = str(task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    db = _db()
    worker = db[WORKERS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    task = _task_doc(tid) or {}
    if not worker:
        return {"ok": False, "task_id": tid, "error": "worker_not_found"}
    executor = worker.get("executor") if isinstance(worker.get("executor"), dict) else {}
    outcome = str(executor.get("outcome") or "").upper()
    if outcome != "PASS":
        return {"ok": False, "task_id": tid, "error": f"worker_not_passed:{outcome or 'unknown'}"}
    repo = str(worker.get("repo") or task.get("repo") or "").strip()
    branch = str(worker.get("branch") or task.get("work_branch") or "").strip()
    commit = executor.get("commit") if isinstance(executor.get("commit"), dict) else {}
    commit_head = str(executor.get("commit_head") or commit.get("head") or task.get("commit_head") or "").strip()
    if not repo or not branch or not commit_head:
        return {"ok": False, "task_id": tid, "error": "missing_verified_repo_branch_or_commit"}
    try:
        validated_branch = local_execution_plane._validate_branch(branch, require_work_branch=True)
    except Exception as exc:
        return {"ok": False, "task_id": tid, "error": f"branch_not_allowed:{exc}"}

    correlation_id = str(task.get("correlation_id") or tid)
    push_res = local_execution_plane.push_branch(
        repo=repo,
        work_branch=validated_branch,
        actor=actor,
        task_id=tid,
        correlation_id=correlation_id,
        idempotency_key=f"devswarm-push-{tid}-{commit_head}",
        remote=remote,
        dry_run=dry_run,
    )
    if not push_res.get("ok"):
        return {
            "ok": False,
            "task_id": tid,
            "repo": repo,
            "branch": validated_branch,
            "commit_head": commit_head,
            "error": "push_branch_failed",
            "push": push_res,
        }

    base_ref = str(base_branch or task.get("base_ref") or "main").strip()
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "task_id": tid,
            "repo": repo,
            "branch": validated_branch,
            "base_branch": base_ref,
            "commit_head": commit_head,
            "would_create_draft_pr": bool(create_draft_pr),
            "push": push_res,
        }

    pr_url: str | None = None
    pr_number: int | None = None
    pr_status = "pushed_no_pr"
    pr_error: str | None = None
    if create_draft_pr:
        existing_cmd = [
            "gh",
            "pr",
            "list",
            "--repo",
            repo,
            "--head",
            validated_branch,
            "--json",
            "url,number",
            "--limit",
            "1",
        ]
        existing = subprocess.run(existing_cmd, capture_output=True, text=True, timeout=60, check=False)
        if existing.returncode == 0:
            try:
                rows = json.loads(existing.stdout or "[]")
            except Exception:
                rows = []
            if isinstance(rows, list) and rows:
                pr_url = str(rows[0].get("url") or "").strip() or None
                pr_number = rows[0].get("number")
                pr_status = "existing_pr_reused"
        if not pr_url:
            title = str(task.get("title") or f"Dev Swarm: {tid}").strip()[:120]
            files_list = executor.get("files_touched") or task.get("files_touched") or []
            files_md = "\n".join(f"- `{p}`" for p in files_list[:20]) or "- (see commit diff)"
            body = (
                f"Automated Draft PR created by InnerOS Dev Swarm for `{tid}`.\n\n"
                f"- **Branch:** `{validated_branch}`\n"
                f"- **Commit:** `{commit_head}`\n"
                f"- **Outcome:** `PASS` (local tests verified before push)\n\n"
                f"### Files touched\n{files_md}\n\n"
                "Requires independent review (`ops_run_independent_review`) / owner approval before merge."
            )
            create_cmd = [
                "gh",
                "pr",
                "create",
                "--draft",
                "--repo",
                repo,
                "--base",
                base_ref,
                "--head",
                validated_branch,
                "--title",
                f"[Dev Swarm] {title}",
                "--body",
                body,
            ]
            created_pr = subprocess.run(create_cmd, capture_output=True, text=True, timeout=60, check=False)
            if created_pr.returncode == 0:
                pr_url = (created_pr.stdout or "").strip().splitlines()[-1].strip() if (created_pr.stdout or "").strip() else None
                m = re.search(r"/pull/(\d+)\b", pr_url or "")
                pr_number = int(m.group(1)) if m else None
                pr_status = "draft_pr_created"
            else:
                pr_status = "draft_pr_failed"
                pr_error = (created_pr.stderr or created_pr.stdout or "gh_pr_create_failed")[:500]

    now_iso = _now()
    handoff_set = {
        "pushed_at": now_iso,
        "pushed_remote": remote,
        "pr_url": pr_url,
        "pr_number": pr_number,
        "pr_status": pr_status,
        "review_status": "awaiting_independent_review" if pr_url else "pushed_pending_pr",
        "updated_at": now_iso,
    }
    db[WORKERS_COL].update_one({"task_id": tid}, {"$set": handoff_set})
    db[coordination_live.OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {
                "work_branch": validated_branch,
                "commit_head": commit_head,
                "pr_url": pr_url,
                "pr_number": pr_number,
                "review_status": handoff_set["review_status"],
                "evidence.pr_url": pr_url,
                "evidence.pr_number": pr_number,
                "evidence.pushed_remote": remote,
                "updated_at": now_iso,
            }
        },
    )
    return {
        "ok": True if (not create_draft_pr or bool(pr_url)) else False,
        "dry_run": False,
        "task_id": tid,
        "repo": repo,
        "branch": validated_branch,
        "base_branch": base_ref,
        "commit_head": commit_head,
        "remote": remote,
        "pr_url": pr_url,
        "pr_number": pr_number,
        "pr_status": pr_status,
        "pr_error": pr_error,
        "review_status": handoff_set["review_status"],
        "push": push_res,
    }
