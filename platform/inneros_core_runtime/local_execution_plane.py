"""Safe local repository execution plane for Ralphi IA.

This module is intentionally boring: no shell strings, no privileged commands,
no production deploys, no secrets, and no edits outside isolated worktrees.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from raphiia_openai import execution_policy

CAPABILITY = "local_execution_plane"
DEFAULT_INNEROS_CORE_ROOT = Path("/home/rlopez/inneros/inneros_core")
DEFAULT_ROOT = DEFAULT_INNEROS_CORE_ROOT / "var" / "local_execution"
MAX_OUTPUT_BYTES_DEFAULT = 60000
MAX_TIMEOUT_SECONDS = 1200
DEV_SWARM_GIT_USER_NAME = "RalfIA Dev Swarm"
DEV_SWARM_GIT_USER_EMAIL = "dev-swarm@inneros.local"
HOST_APPROVALS_COL = "ralfia_host_approvals"

REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
NESTED_REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BRANCH_PATTERN = re.compile(r"^(codex|chatgpt|cursor|antigravity|gemini|local-agent|dev-swarm)/[A-Za-z0-9._/-]+$")
PROTECTED_BRANCHES = {"main", "master", "production", "prod", "develop"}
OWNER_APPROVED_GITHUB_OWNERS = {"Rafa-Innerchispa", "rafagye"}
OWNER_APPROVED_NESTED_REPOS = {
    "gitlab-community/gitlab-org/gitlab-runner",
    "gitlab-community/gitlab-org/gitlab",
}
OWNER_APPROVED_ALLOWED_PATHS = [
    "app",
    "components",
    "docs",
    "infra",
    "lib",
    "modules",
    "public",
    "scripts",
    "src",
    "tests",
    "AGENT_CONTRACT.md",
    "BASELINE_PROVENANCE.md",
    "DEPLOYMENT.md",
    "README.md",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "pyproject.toml",
    "requirements.txt",
    "tsconfig.json",
    "next.config.js",
    "next.config.mjs",
    "vite.config.ts",
]
OWNER_APPROVED_REMOTE_POLICIES: dict[str, dict[str, str]] = {
    "Rafa-Innerchispa/gitlab-community-contrib": {
        "origin": "https://gitlab.com/gitlab-community/gitlab-org/gitlab.git",
    },
    "Rafa-Innerchispa/hyperloom-r9700-experimental": {
        "origin": "https://github.com/Rafa-Innerchispa/hyperloom-r9700-experimental.git",
        "upstream": "https://github.com/AMD-AGI/Hyperloom.git",
    },
    "gitlab-community/gitlab-org/gitlab-runner": {
        "origin": "https://gitlab.com/rafagye/gitlab-runner.git",
        "community": "https://gitlab.com/gitlab-community/gitlab-org/gitlab-runner.git",
    },
    "gitlab-community/gitlab-org/gitlab": {
        "origin": "https://gitlab.com/gitlab-community/gitlab-org/gitlab.git",
        "upstream": "https://gitlab.com/gitlab-org/gitlab.git",
    },
    "gitlab-org/gitlab": {
        "origin": "https://gitlab.com/gitlab-community/gitlab-org/gitlab.git",
        "upstream": "https://gitlab.com/gitlab-org/gitlab.git",
    },
}
VERIFIED_GIT_AUTHORS_ENV = "RALFIA_VERIFIED_GIT_AUTHORS_JSON"
DENIED_PATH_PARTS = {
    ".env",
    ".ssh",
    ".gnupg",
    "secrets",
    "secret",
    "backup",
    "backups",
    "dump",
    "dumps",
    "private",
    "credentials",
    "node_modules",
    "venv",
    ".venv",
    "__pycache__",
}
SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|token|secret|password|passwd|private[_-]?key)\s*[:=]\s*[^\s]+"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"gh[opsu]_[A-Za-z0-9_]{20,}"),
    re.compile(r"glpat-[A-Za-z0-9_.-]{10,}"),
]

ALLOWLISTED_COMMANDS: dict[str, list[tuple[str, ...]]] = {
    "ecosystem-core-docs": [
        ("git", "status", "--short", "--branch"),
        ("git", "diff", "--check"),
        ("git", "diff", "--stat"),
        ("git", "diff", "--name-only"),
        ("git", "log", "--oneline", "-n"),
        ("python", "-m", "json.tool"),
        ("python3", "-m", "json.tool"),
    ],
    "docs_git_markdown": [
        ("git", "status", "--short", "--branch"),
        ("git", "diff", "--check"),
        ("git", "diff", "--stat"),
        ("git", "diff", "--name-only"),
        ("git", "log", "--oneline", "-n"),
    ],
    "go_gitlab_runner": [
        ("git", "status", "--short", "--branch"),
        ("git", "diff", "--check"),
        ("git", "diff", "--stat"),
        ("git", "diff", "--name-only"),
        ("git", "log", "--oneline", "-n"),
        ("git", "log", "--format=fuller", "-1"),
        ("git", "commit", "--amend", "-m"),
        ("go", "version"),
        ("go", "test"),
        ("go", "build"),
        ("go", "vet"),
        ("make", "tools"),
        ("make", "development_setup"),
        ("make", "lint"),
        ("gofmt", "-l"),
        ("gofmt", "-d"),
        ("gofmt", "-w"),
        ("scripts/lint-docs",),
        ("scripts/lint-i18n-docs",),
        ("glab", "issue", "view"),
        ("glab", "issue", "list"),
        ("glab", "mr", "view"),
        ("glab", "mr", "list"),
    ],
    "python-tests": [
        ("python", "-m", "pytest"),
        ("python3", "-m", "pytest"),
        ("pytest",),
        ("python", "-m", "unittest"),
        ("python3", "-m", "unittest"),
        ("python", "-m", "compileall"),
        ("python3", "-m", "compileall"),
        ("git", "status", "--short", "--branch"),
        ("git", "diff", "--check"),
        ("git", "diff", "--stat"),
        ("git", "diff", "--name-only"),
        ("agy", "--help"),
        ("agy", "--status"),
        ("agy", "--inbox"),
        ("agy", "--version"),
        ("scripts/agy", "--help"),
        ("scripts/agy", "--status"),
        ("scripts/agy", "--inbox"),
        ("scripts/agy", "--version"),
        ("/home/rlopez/.local/bin/agy", "--status"),
    ],
    "node-tests": [
        ("npm", "test"),
        ("npm", "run", "test"),
        ("npm", "run", "lint"),
        ("npm", "run", "build"),
        ("git", "status", "--short", "--branch"),
        ("git", "diff", "--check"),
        ("git", "diff", "--stat"),
        ("git", "diff", "--name-only"),
    ],
    "studio-render-preflight": [
        ("python3", "-m", "py_compile"),
        ("python", "-m", "py_compile"),
        ("git", "status", "--short", "--branch"),
        ("git", "diff", "--stat"),
        ("git", "diff", "--name-only"),
    ],
}

DEFAULT_REPO_PROFILES = {
    "Rafa-Innerchispa/inneros": {
        "profile": "python-tests",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/innerops-agentic-platform",
        "allowed_paths": [
            "agents_pool",
            "config",
            "docs",
            "infra",
            "modules",
            "platform",
            "scripts",
            "services",
            "tenants",
        ],
    },
    "Rafa-Innerchispa/ralphiia-ecosystem-core": {
        "profile": "ecosystem-core-docs",
        "allowed_paths": ["bootstrap", "contracts", "docs", "ops", "registry", "runbooks"],
    },
    "Rafa-Innerchispa/ralfi-ia-platform": {
        "profile": "ecosystem-core-docs",
        "allowed_paths": ["companies", "docs"],
    },
    "Rafa-Innerchispa/ghostbridge-kiroween-2026": {
        "profile": "python-tests",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/ghostbridge-kiroween-2026",
        "package_roots": ["."],
        "allowed_paths": [
            "docs",
            "evidence",
            "fixtures",
            "ghostbridge",
            "live_lab",
            "powers",
            "tests",
            "tools",
            "README.md",
            "ARCHITECTURE.md",
            "KIRO.md",
            "LICENSE",
            "AGENTS.md",
        ],
    },
    "Rafa-Innerchispa/inneros-local-studio": {
        "profile": "studio-render-preflight",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/inneros-local-studio",
        "package_roots": ["."],
        "allowed_paths": [
            "docs",
            "episodes",
            "scripts",
            "src",
            "tests",
            "assets",
            "README.md",
            "pyproject.toml",
            "requirements.txt",
        ],
    },
    "Rafa-Innerchispa/innerspark-workforce-ai": {
        "profile": "node-tests",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/innerspark-workforce-ai",
        "package_roots": ["services/femar-mvp-core"],
        "allowed_paths": [
            "app",
            "components",
            "docs",
            "lib",
            "public",
            "scripts",
            "services",
            "src",
            "tests",
            "README.md",
            "package.json",
            "package-lock.json",
            "pnpm-lock.yaml",
            "tsconfig.json",
            "next.config.js",
            "next.config.mjs",
            "vite.config.ts",
        ],
    },
    "Rafa-Innerchispa/innerops-service-ops": {
        "profile": "node-tests",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/innerops-service-ops",
        "package_roots": ["."],
        "allowed_paths": [
            "app",
            "components",
            "docs",
            "lib",
            "public",
            "scripts",
            "src",
            "tests",
            "AGENT_CONTRACT.md",
            "BASELINE_PROVENANCE.md",
            "DEPLOYMENT.md",
            "README.md",
            "package.json",
            "package-lock.json",
            "pnpm-lock.yaml",
            "tsconfig.json",
            "next.config.js",
            "next.config.mjs",
            "vite.config.ts",
        ],
    },
    "Rafa-Innerchispa/inneros-forensic-replay": {
        "profile": "python-tests",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/inneros-forensic-replay",
        "package_roots": ["."],
        "allowed_paths": [
            "docs",
            "examples",
            "inneros_forensic_replay",
            "scripts",
            "src",
            "tests",
            "README.md",
            "pyproject.toml",
            "requirements.txt",
            "setup.py",
        ],
    },
    "Rafa-Innerchispa/innerops-agentic-platform": {
        "profile": "python-tests",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/innerops-agentic-platform",
        "package_roots": ["platform", "."],
        "allowed_paths": [
            "app",
            "components",
            "docs",
            "lib",
            "public",
            "scripts",
            "src",
            "tests",
            "platform/inneros_core_runtime",
            "platform/raphiia_openai",
            "platform/tests",
            "platform/pyproject.toml",
            "BASELINE_PROVENANCE.md",
            "AGENT_CONTRACT.md",
            "DEPLOYMENT.md",
            "README.md",
            "platform/package.json",
            "package.json",
            "package-lock.json",
            "pnpm-lock.yaml",
            "tsconfig.json",
            "next.config.js",
            "next.config.mjs",
            "vite.config.ts",
        ],
    },
    "Rafa-Innerchispa/amd-ralfiia-hybrid-ops-copilot": {
        "profile": "python-tests",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/amd-ralfiia-hybrid-ops-copilot",
        "package_roots": ["."],
        "allowed_paths": [
            "agent_smart_quoter",
            "agent_watchdog",
            "backend",
            "docs",
            "scripts",
            "shared",
            "src",
            "tests",
            "track1_agent",
            "track2_agent",
            "ui",
            "README.md",
            "docker-compose.yml",
            "requirements.txt",
            "pyproject.toml",
        ],
    },
    "Rafa-Innerchispa/hyperloom-r9700-experimental": {
        "profile": "python-tests",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/hyperloom-r9700-experimental",
        "package_roots": ["."],
        "allowed_paths": [
            "backend",
            "docs",
            "examples",
            "hyperloom",
            "scripts",
            "src",
            "tests",
            "README.md",
            "pyproject.toml",
            "requirements.txt",
            "setup.py",
        ],
    },
    "Rafa-Innerchispa/infralens-ocr-amd": {
        "profile": "python-tests",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/infralens-ocr-amd",
        "package_roots": ["app", "demo", "."],
        "allowed_paths": [
            "app",
            "demo",
            "docs",
            "scripts",
            "tests",
            "README.md",
            "pyproject.toml",
            "requirements.txt",
            "Dockerfile",
            "Dockerfile.presentation",
            "docker-compose.presentation.yml",
        ],
    },
    "Rafa-Innerchispa/inneros-dmx-engine": {
        "profile": "python-tests",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/inneros-dmx-engine",
        "package_roots": ["."],
        "allowed_paths": [
            "src",
            "tests",
            "docs",
            "scripts",
            "config",
            "systemd",
            "README.md",
            "pyproject.toml",
            "requirements.txt",
            "docker-compose.yml",
        ],
    },
    "Rafa-Innerchispa/inneros-ambient-guardian-amazon-2026": {
        "profile": "python-tests",
        "source_path": "/home/rlopez/inneros/inneros_core/workspaces/inneros-ambient-guardian-amazon-2026",
        "package_roots": ["."],
        "allowed_paths": [
            "docs",
            "scripts",
            "src",
            "tests",
            "README.md",
            "devpost-submission.md",
            "pyproject.toml",
            "requirements.txt",
            "Dockerfile",
        ],
    }
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _safe_scope_text(value: str, *, allow_empty: bool = True) -> str:
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9_.:/@ -]{1,160}", text):
        raise ValueError("approval_scope_invalid")
    return text


def issue_host_approval(
    action: str,
    repo: str = "",
    project_id: str = "",
    node: str = "primary",
    actor: str = "chatgpt",
    task_id: str = "",
    correlation_id: str = "",
    ttl_minutes: int = 15,
    reason: str = "",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Issue an audited short-lived approval scoped to one host action."""
    try:
        _require_metadata(actor, task_id or "manual", correlation_id or "manual")
        safe_action = _safe_scope_text(action, allow_empty=False)
        safe_repo = ""
        if repo:
            if not (_repo_name_allowed(repo) or NESTED_REPO_PATTERN.match(repo)):
                raise ValueError("repo_must_be_owner_name")
            safe_repo = repo
        safe_project = _safe_scope_text(project_id)
        safe_node = _safe_scope_text(node or "primary", allow_empty=False)
        ttl = max(1, min(int(ttl_minutes or 15), 60))
        now = datetime.now(timezone.utc)
        approval_id = "hostap_" + secrets.token_urlsafe(18)
        doc = {
            "approval_id": approval_id,
            "status": "active",
            "action": safe_action,
            "repo": safe_repo,
            "project_id": safe_project,
            "node": safe_node,
            "actor": actor,
            "task_id": task_id or "manual",
            "correlation_id": correlation_id or "manual",
            "reason": _redact(reason)[:500],
            "created_at": now.isoformat(),
            "expires_at": (now + timedelta(minutes=ttl)).isoformat(),
            "ttl_minutes": ttl,
        }
        if dry_run:
            return {"ok": True, "dry_run": True, "would_issue": {k: v for k, v in doc.items() if k != "approval_id"}}
        from raphiia_openai import mongo_store

        mongo_store.get_db()[HOST_APPROVALS_COL].insert_one(dict(doc))
        return {"ok": True, "approval_id": approval_id, "scope": {k: doc[k] for k in ("action", "repo", "project_id", "node", "expires_at")}}
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def validate_host_approval(
    approval_id: str,
    action: str,
    repo: str = "",
    project_id: str = "",
    node: str = "primary",
) -> dict[str, Any]:
    """Validate that a host approval is active, unexpired and scope-compatible."""
    try:
        if not str(approval_id or "").startswith("hostap_"):
            return {"ok": False, "error": "approval_id_invalid"}
        safe_action = _safe_scope_text(action, allow_empty=False)
        safe_repo = repo or ""
        safe_project = _safe_scope_text(project_id)
        safe_node = _safe_scope_text(node or "primary", allow_empty=False)
        from raphiia_openai import mongo_store

        doc = mongo_store.get_db()[HOST_APPROVALS_COL].find_one({"approval_id": approval_id}, {"_id": 0})
        if not doc:
            return {"ok": False, "error": "approval_not_found"}
        if str(doc.get("status") or "") != "active":
            return {"ok": False, "error": "approval_not_active"}
        expires = _parse_dt(doc.get("expires_at"))
        if not expires or expires <= datetime.now(timezone.utc):
            return {"ok": False, "error": "approval_expired"}
        mismatches = []
        for key, requested in (("action", safe_action), ("repo", safe_repo), ("project_id", safe_project), ("node", safe_node)):
            approved = str(doc.get(key) or "")
            if approved and approved != requested:
                mismatches.append(key)
        if mismatches:
            return {"ok": False, "error": "approval_scope_mismatch", "mismatches": mismatches}
        return {"ok": True, "approval_id": approval_id, "scope": {k: doc.get(k) for k in ("action", "repo", "project_id", "node", "expires_at")}}
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def _redact(value: str) -> str:
    redacted = value or ""
    for pattern in SECRET_PATTERNS:
        redacted = pattern.sub(
            lambda m: m.group(0).split("=", 1)[0].split(":", 1)[0] + "=[REDACTED]"
            if re.search(r"[:=]", m.group(0))
            else "[REDACTED]",
            redacted,
        )
    return redacted


def _bounded_output(text: str, max_bytes: int) -> str:
    raw = _redact(text or "")
    encoded = raw.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return raw
    return encoded[:max_bytes].decode("utf-8", errors="replace") + "\n[TRUNCATED]"


def _parse_git_remotes(output: str) -> dict[str, dict[str, str]]:
    remotes: dict[str, dict[str, str]] = {}
    for line in str(output or "").splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        name, url, mode_raw = parts[0], parts[1], parts[2]
        mode = mode_raw.strip("()")
        if mode in {"fetch", "push"}:
            remotes.setdefault(name, {})[mode] = url
    return remotes


def _remote_policy(repo: str) -> dict[str, str]:
    from inneros_core_runtime import gitlab_contributor_policy as gcp

    canonical = gcp.canonical_contributor_repo(repo)
    policy = dict(OWNER_APPROVED_REMOTE_POLICIES.get(repo) or OWNER_APPROVED_REMOTE_POLICIES.get(canonical) or {})
    if gcp.is_contributor_policy_repo(repo) or repo in gcp.LOGICAL_REPO_ALIASES:
        fork = gcp.resolve_authenticated_write_fork()
        if fork.get("ok"):
            policy.setdefault("upstream", gcp.UPSTREAM_GIT_URL)
            policy["origin"] = str(fork.get("write_fork_git_url") or policy.get("origin") or "")
    return policy


def _validate_remote_for_push(repo: str, worktree: Path, remote_name: str) -> dict[str, Any]:
    remotes_res = _run(["git", "remote", "-v"], worktree, timeout_seconds=30)
    remotes = _parse_git_remotes(remotes_res.get("stdout") or "")
    if remote_name not in remotes:
        return {"ok": False, "error": "remote_missing", "remote": remote_name, "remotes": remotes}
    urls = remotes.get(remote_name) or {}
    policy = _remote_policy(repo)
    expected = policy.get(remote_name)
    if expected:
        fetch_url = urls.get("fetch") or ""
        push_url = urls.get("push") or fetch_url
        if fetch_url != expected or push_url != expected:
            return {"ok": False, "error": "remote_url_mismatch", "remote": remote_name, "expected_url": expected, "actual": urls, "remotes": remotes}
    elif repo in OWNER_APPROVED_REMOTE_POLICIES:
        return {"ok": False, "error": "remote_not_in_repo_policy", "remote": remote_name, "allowed_remotes": sorted(policy), "remotes": remotes}
    from inneros_core_runtime import gitlab_contributor_policy as gcp

    if gcp.is_contributor_policy_repo(repo) and remote_name == "upstream":
        push_url = urls.get("push") or urls.get("fetch") or ""
        if push_url and push_url.rstrip("/") == gcp.UPSTREAM_GIT_URL.rstrip("/"):
            return {
                "ok": False,
                "error": "upstream_push_forbidden",
                "remote": remote_name,
                "policy": "upstream_read_fetch_only",
                "remotes": remotes,
            }
    return {"ok": True, "remote": remote_name, "url": expected or (urls.get("push") or urls.get("fetch")), "remotes": remotes, "remote_output": remotes_res}


def _slug(repo: str) -> str:
    return repo.replace("/", "__")


def _repo_name_allowed(repo: str) -> bool:
    from inneros_core_runtime import gitlab_contributor_policy as gcp

    item = (repo or "").strip()
    return bool(
        REPO_PATTERN.match(item)
        or item in OWNER_APPROVED_NESTED_REPOS
        or gcp.is_contributor_policy_repo(item)
    )


def _root() -> Path:
    configured_root = os.getenv("RALFIA_LOCAL_EXEC_ROOT", "").strip()
    if configured_root:
        resolved = Path(configured_root).expanduser().resolve()
        legacy = Path("/home/rlopez/projects/inneros-local-execution-worktrees")
        if resolved == legacy or legacy in resolved.parents:
            inneros_core = Path(os.getenv("INNEROS_CORE_ROOT", str(DEFAULT_INNEROS_CORE_ROOT))).expanduser()
            return (inneros_core / "var" / "local_execution").resolve()
        return resolved
    inneros_core = Path(os.getenv("INNEROS_CORE_ROOT", str(DEFAULT_INNEROS_CORE_ROOT))).expanduser()
    return (inneros_core / "var" / "local_execution").resolve()


def _load_repo_profiles() -> dict[str, dict[str, Any]]:
    raw = os.getenv("RALFIA_LOCAL_EXEC_REPOS_JSON", "").strip()
    profiles = dict(DEFAULT_REPO_PROFILES)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                profiles.update(parsed)
        except json.JSONDecodeError:
            pass
    return profiles


def _registry_repo_profiles() -> dict[str, dict[str, Any]]:
    try:
        from raphiia_openai import project_runtime_registry as prr

        data = prr._load()
    except Exception:
        return {}
    profiles: dict[str, dict[str, Any]] = {}
    for entry in (data.get("projects") or {}).values():
        repo = str(entry.get("repo") or "")
        if not _repo_name_allowed(repo):
            continue
        path = (entry.get("paths") or {}).get("primary") or ""
        try:
            safe = prr._safe_path(path)
        except Exception:
            continue
        known = DEFAULT_REPO_PROFILES.get(repo, {})
        known_source = str(known.get("source_path") or "").strip()
        if known_source:
            try:
                canonical = Path(known_source).expanduser().resolve()
                if (canonical / ".git").exists():
                    safe = canonical
            except Exception:
                pass
        contrib = _gitlab_contributor_repo_config(repo)
        if contrib:
            profiles[repo] = {
                **contrib,
                "source_path": str(contrib.get("source_path") or safe),
                "project_id": entry.get("project_id"),
                "registry_backed": True,
            }
            continue
        detected_profile = "node-tests" if (safe / "package.json").exists() else "python-tests"
        registered_profile = str(entry.get("allowed_commands_profile") or "").strip()
        known_profile = str(known.get("profile") or "").strip()
        generic = {"python-tests", "node-tests"}
        if known_profile and known_profile not in generic:
            profile = known_profile
        elif registered_profile in generic and registered_profile != detected_profile and registered_profile != known_profile:
            profile = detected_profile
        else:
            profile = registered_profile or known_profile or detected_profile
        profiles[repo] = {
            "profile": profile,
            "source_path": str(safe),
            "allowed_paths": entry.get("allowed_paths") or known.get("allowed_paths") or OWNER_APPROVED_ALLOWED_PATHS,
            "package_roots": entry.get("package_roots") or known.get("package_roots") or ["."],
            "worktrees_path": str(_root() / "worktrees" / _slug(repo)),
            "project_id": entry.get("project_id"),
            "registry_backed": True,
        }
    return profiles


def _repo_config(repo: str) -> dict[str, Any]:
    if not _repo_name_allowed(repo or ""):
        raise ValueError("repo_must_be_owner_name")
    saved_env = {key: os.environ.get(key) for key in ("INNEROS_CORE_ROOT", "RALFIA_LOCAL_EXEC_ROOT")}
    owner_auto = _owner_approved_repo_config(repo)
    profiles = _load_repo_profiles()
    try:
        registry = _registry_repo_profiles()
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    if repo in registry:
        conf = dict(registry[repo])
    elif repo in profiles:
        conf = dict(profiles[repo])
    else:
        conf = owner_auto
        if not conf:
            raise PermissionError("repo_not_allowlisted")
    root = _root()
    conf.setdefault("profile", "python-tests")
    conf.setdefault("allowed_paths", ["."])
    conf.setdefault("package_roots", [])
    conf.setdefault("source_path", str(root / "repos" / _slug(repo)))
    conf.setdefault("worktrees_path", str(root / "worktrees" / _slug(repo)))
    return _merge_contributor_repo_config(repo, conf)


def _merge_contributor_repo_config(repo: str, conf: dict[str, Any]) -> dict[str, Any]:
    contrib = _gitlab_contributor_repo_config(repo)
    if not contrib:
        return conf
    merged = dict(conf)
    for key in (
        "profile",
        "allowed_paths",
        "package_roots",
        "source_path",
        "worktrees_path",
        "contributor_ops",
        "contributor_upstream",
        "contributor_write_repo",
        "owner_approved_auto",
    ):
        if key in contrib:
            merged[key] = contrib[key]
    return merged


def _gitlab_contributor_repo_config(repo: str) -> dict[str, Any] | None:
    from inneros_core_runtime import gitlab_contributor_policy as gcp

    item = (repo or "").strip()
    if not gcp.is_contributor_policy_repo(item) and item not in gcp.LOGICAL_REPO_ALIASES:
        return None
    core = Path(os.getenv("INNEROS_CORE_ROOT", str(DEFAULT_INNEROS_CORE_ROOT))).expanduser().resolve()
    write_repo = gcp.canonical_contributor_repo(item)
    source = (core / "var" / "local_execution" / "repos" / write_repo.replace("/", "__")).resolve()
    return {
        "profile": "ruby-tests-local-only",
        "source_path": str(source),
        "allowed_paths": [
            "app",
            "bin",
            "config",
            "db",
            "doc",
            "ee",
            "lib",
            "public",
            "spec",
            "rubocop",
            ".rubocop_todo/mcp/versioned_method_naming.yml",
            "scripts",
            "vendor",
            "AGENTS.md",
            "Gemfile",
            "Gemfile.lock",
            "Rakefile",
            "README.md",
        ],
        "package_roots": ["."],
        "worktrees_path": str(_root() / "worktrees" / _slug(item)),
        "owner_approved_auto": True,
        "contributor_ops": True,
        "contributor_upstream": gcp.UPSTREAM_PROJECT,
        "contributor_write_repo": write_repo,
    }


def _owner_approved_repo_config(repo: str) -> dict[str, Any] | None:
    # Select the Go GitLab Runner policy before the Ruby GitLab project policy.
    # Selective rescue of safe behavior from historical PR #126: no branch replay.
    if repo == "gitlab-community/gitlab-org/gitlab-runner":
        core = Path(os.getenv("INNEROS_CORE_ROOT", str(DEFAULT_INNEROS_CORE_ROOT))).expanduser().resolve()
        workspace_root = (core / "workspaces").resolve()
        source = (workspace_root / "gitlab-runner").resolve()
        if source == workspace_root or workspace_root not in source.parents:
            return None
        if not source.exists() or not (source / ".git").exists():
            return None
        return {
            "profile": "go_gitlab_runner",
            "source_path": str(source),
            "allowed_paths": [
                "commands", "common", "executors", "helpers", "internal",
                "network", "shells", "scripts", "docs", "tests", ".gitlab",
                "README.md", "CONTRIBUTING.md", "AGENTS.md", "go.mod",
                "go.sum", "Makefile",
            ],
            "package_roots": ["."],
            "worktrees_path": str(_root() / "worktrees" / _slug(repo)),
            "owner_approved_auto": True,
            "external_nested_fork": True,
            "contributor_ops": True,
            "contributor_upstream": "gitlab-org/gitlab-runner",
            "contributor_write_repo": "gitlab-community/gitlab-org/gitlab-runner",
        }
    contrib = _gitlab_contributor_repo_config(repo)
    if contrib:
        return contrib
    if repo in OWNER_APPROVED_NESTED_REPOS:
        core = Path(os.getenv("INNEROS_CORE_ROOT", str(DEFAULT_INNEROS_CORE_ROOT))).expanduser().resolve()
        source = (core / "workspaces" / "gitlab-runner").resolve()
        workspace_root = (core / "workspaces").resolve()
        if source != workspace_root and workspace_root not in source.parents:
            return None
        if not source.exists() or not (source / ".git").exists():
            return None
        return {
            "profile": "go_gitlab_runner",
            "source_path": str(source),
            "allowed_paths": ["docs/configuration/init.md", "README.md", "CONTRIBUTING.md", "AGENTS.md"],
            "package_roots": ["."],
            "worktrees_path": str(_root() / "worktrees" / _slug(repo)),
            "owner_approved_auto": True,
            "external_nested_fork": True,
        }
    owner, name = repo.split("/", 1)
    if owner not in OWNER_APPROVED_GITHUB_OWNERS:
        return None
    core = Path(os.getenv("INNEROS_CORE_ROOT", str(DEFAULT_INNEROS_CORE_ROOT))).expanduser().resolve()
    source = (core / "workspaces" / name).resolve()
    workspace_root = (core / "workspaces").resolve()
    if source != workspace_root and workspace_root not in source.parents:
        return None
    if not source.exists() or not (source / ".git").exists():
        return None
    known = DEFAULT_REPO_PROFILES.get(repo, {})
    profile = str(known.get("profile") or ("node-tests" if (source / "package.json").exists() else "python-tests"))
    return {
        "profile": profile,
        "source_path": str(source),
        "allowed_paths": list(known.get("allowed_paths") or OWNER_APPROVED_ALLOWED_PATHS),
        "package_roots": list(known.get("package_roots") or []),
        "owner_approved_auto": True,
        "repo_class": known.get("repo_class") or "owner-approved",
    }


def _resolve_under(base: Path, path: str | Path) -> Path:
    base_r = base.resolve()
    target = (base_r / path).resolve()
    if target != base_r and base_r not in target.parents:
        raise PermissionError("path_outside_workspace")
    return target


def _validate_relative_path(path: str, allowed_paths: list[str]) -> str:
    rel = (path or "").replace("\\", "/").strip("/")
    while rel.startswith("./"):
        rel = rel[2:]
    if not rel or rel.startswith("../") or "/../" in rel or rel == "..":
        raise PermissionError("path_traversal_denied")
    parts = {part.lower() for part in rel.split("/") if part}
    if parts & DENIED_PATH_PARTS:
        raise PermissionError("secret_or_generated_path_denied")
    allowed = [p.strip("/").replace("\\", "/") for p in allowed_paths or ["."]]
    allowed = [p[2:] if p.startswith("./") else p for p in allowed]
    if "." not in allowed and not any(rel == prefix or rel.startswith(prefix + "/") for prefix in allowed):
        raise PermissionError("path_not_allowed_for_repo_profile")
    return rel


def _validate_branch(branch: str, *, require_work_branch: bool = False, allow_protected: bool = False) -> str:
    value = (branch or "").strip()
    if not value:
        raise ValueError("branch_required")
    if value in PROTECTED_BRANCHES and not allow_protected:
        raise PermissionError("protected_branch_denied")
    if require_work_branch and not BRANCH_PATTERN.match(value):
        raise PermissionError("work_branch_prefix_denied")
    return value


def _require_metadata(actor: str, task_id: str, correlation_id: str, idempotency_key: str | None = None) -> None:
    if not (actor or "").strip():
        raise ValueError("actor_required")
    if not (task_id or "").strip():
        raise ValueError("task_id_required")
    if not (correlation_id or "").strip():
        raise ValueError("correlation_id_required")
    if idempotency_key is not None and not idempotency_key.strip():
        raise ValueError("idempotency_key_required")


def _execution_env() -> dict[str, str]:
    import sys

    env = dict(os.environ)
    # Include existing user-local Ruby managers before system binaries. No installs or
    # interactive shell activation are required for systemd/service execution.
    home = Path.home()
    ruby_shims = [
        home / ".local/share/mise/shims",
        home / ".rbenv/shims",
        home / ".asdf/shims",
        Path("/opt/inneros/toolchains/ruby/bin"),
    ]
    path_parts = [
        *(str(path) for path in ruby_shims if path.is_dir()),
        str(Path(sys.executable).parent),
        "/home/rlopez/inneros/inneros_core/platform/venv/bin",
        "/home/rlopez/inneros/inneros_core/tools/go/bin",
        "/home/rlopez/.local/opt",
        "/home/rlopez/.local/bin",
        "/home/rlopez/.nvm/versions/node/v24.18.0/bin",
        "/home/rlopez/.nvm/versions/node/v20.20.2/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ]
    existing = [part for part in path_parts if Path(part).exists()]
    current = env.get("PATH", "")
    env["PATH"] = ":".join([*existing, current] if current else existing)
    return env


def _is_python_or_pytest_argv(argv: list[str]) -> bool:
    if not argv:
        return False
    first = Path(str(argv[0])).name.lower()
    return first in {"python", "python3", "pytest"} or first.startswith("python3.")


def _run(argv: list[str], cwd: Path, *, timeout_seconds: int = 120, max_output_bytes: int = MAX_OUTPUT_BYTES_DEFAULT) -> dict[str, Any]:
    timeout = max(1, min(int(timeout_seconds or 120), MAX_TIMEOUT_SECONDS))
    run_env = _execution_env()
    run_cwd = cwd
    run_argv = list(argv)
    # Prevent repo-root platform/ directory (e.g. innerops-agentic-platform) from
    # shadowing Python's stdlib 'platform' module when running python/pytest.
    platform_subdir = cwd / "platform"
    if _is_python_or_pytest_argv(run_argv) and (platform_subdir / "inneros_core_runtime").is_dir():
        run_env["PYTHONSAFEPATH"] = "1"
        existing_pp = run_env.get("PYTHONPATH", "").strip()
        p_str = str(platform_subdir)
        parts = [p for p in existing_pp.split(os.pathsep) if p and p != p_str and p != str(cwd)]
        run_env["PYTHONPATH"] = os.pathsep.join([p_str, *parts])
        if any(a == "pytest" or Path(str(a)).name == "pytest" for a in run_argv[:3]):
            run_cwd = platform_subdir
            rewritten: list[str] = []
            has_import_mode = False
            for arg in run_argv:
                if arg == "--rootdir=platform":
                    rewritten.append(f"--rootdir={p_str}")
                    continue
                if arg.startswith("--import-mode"):
                    has_import_mode = True
                if arg.startswith("platform/"):
                    rewritten.append(arg[len("platform/") :])
                else:
                    rewritten.append(arg)
            if not has_import_mode:
                try:
                    idx = next(
                        i for i, a in enumerate(rewritten) if a == "pytest" or Path(str(a)).name == "pytest"
                    )
                    rewritten.insert(idx + 1, "--import-mode=importlib")
                except StopIteration:
                    pass
            run_argv = rewritten
    proc = subprocess.run(
        run_argv,
        cwd=str(run_cwd),
        env=run_env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    stdout = _bounded_output(proc.stdout, max_output_bytes)
    stderr = _bounded_output(proc.stderr, max_output_bytes)
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "argv": argv,
    }


def _run_with_env(
    argv: list[str],
    cwd: Path,
    env: dict[str, str],
    *,
    timeout_seconds: int = 120,
    max_output_bytes: int = MAX_OUTPUT_BYTES_DEFAULT,
) -> dict[str, Any]:
    timeout = max(1, min(int(timeout_seconds or 120), MAX_TIMEOUT_SECONDS))
    run_env = _execution_env()
    run_env.update(env)
    safe_env = {key: _redact(value) for key, value in env.items() if key != "GITLAB_TOKEN"}
    proc = subprocess.run(
        argv,
        cwd=str(cwd),
        env=run_env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": _bounded_output(proc.stdout, max_output_bytes),
        "stderr": _bounded_output(proc.stderr, max_output_bytes),
        "argv": argv,
        "env": safe_env,
    }


def _owner_vault_gitlab_token() -> tuple[str, str]:
    try:
        from raphiia_openai import owner_vault

        cred = owner_vault.get_owner_credential("personal_access_token", category="gitlab", reveal=True)
        secret = str(cred.get("secret") or "").strip() if cred.get("ok") else ""
        if secret:
            return secret, "owner_vault:gitlab/personal_access_token"
    except Exception:
        pass
    env_secret = (os.getenv("GITLAB_TOKEN") or os.getenv("GITLAB_ACCESS_TOKEN") or os.getenv("GLAB_TOKEN") or "").strip()
    if env_secret:
        return env_secret, "env:GITLAB_TOKEN"
    return "", "missing"


@contextmanager
def _gitlab_push_auth_env(remote_url: str) -> Iterator[dict[str, str]]:
    if "gitlab.com" not in (remote_url or "").lower():
        yield {"GIT_TERMINAL_PROMPT": "0"}
        return
    token, source = _owner_vault_gitlab_token()
    if not token:
        yield {"GIT_TERMINAL_PROMPT": "0", "INNEROS_GITLAB_TOKEN_SOURCE": source}
        return
    fd, askpass = tempfile.mkstemp(prefix="inneros-local-exec-gitlab-askpass-", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n")
            fh.write("case \"$1\" in\n")
            fh.write("  *Username*) printf '%s\\n' 'oauth2' ;;\n")
            fh.write("  *Password*) printf '%s\\n' \"$GITLAB_TOKEN\" ;;\n")
            fh.write("  *) printf '\\n' ;;\n")
            fh.write("esac\n")
        os.chmod(askpass, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
        yield {
            "GIT_ASKPASS": askpass,
            "GIT_TERMINAL_PROMPT": "0",
            "GITLAB_TOKEN": token,
            "INNEROS_GITLAB_TOKEN_SOURCE": source,
        }
    finally:
        try:
            os.unlink(askpass)
        except FileNotFoundError:
            pass


def _normalize_allowlist_command(command: list[str]) -> list[str]:
    if not command:
        return command
    head = str(command[0])
    if head.endswith("/python3") or head.endswith("/python"):
        return ["python3", *command[1:]]
    if head in {"python", "python3"}:
        return ["python3", *command[1:]]
    return command


_BOUNDED_PYTHON_C_SNIPPETS = (
    "import sys; sys.exit(0)",
    "lab_transport_status",
    "render_episode",
)


def _bounded_python_inline_allowed(command: list[str]) -> bool:
    if len(command) != 3 or command[0] != "python3" or command[1] != "-c":
        return False
    snippet = str(command[2] or "")
    if not snippet or len(snippet) > 4096 or "\x00" in snippet:
        return False
    if re.search(r"[|`$<>]", snippet):
        return False
    return any(marker in snippet for marker in _BOUNDED_PYTHON_C_SNIPPETS)


def _command_allowed(command: list[str], profile: str) -> bool:
    if not command or any(not isinstance(part, str) or not part for part in command):
        return False
    command = _normalize_allowlist_command(command)
    if _bounded_python_inline_allowed(command):
        return True
    scan_parts = command[:2] if len(command) >= 2 and command[0] == "python3" and command[1] == "-c" else command
    if any(re.search(r"[;&|`$<>]", part) for part in scan_parts):
        return False
    allowed = ALLOWLISTED_COMMANDS.get(profile, [])
    for prefix in allowed:
        if tuple(command[: len(prefix)]) == prefix:
            return True
    return False


def _docker_build_command_allowed(command: list[str]) -> bool:
    """Allow only bounded Docker build/inspection/smoke commands.

    This profile rejects arbitrary docker flags, host mounts, privileged
    execution, registry pushes, and build contexts outside the worktree.
    """
    if not command or command[0] != "docker":
        return False
    if any(re.search(r"[;&|`$<>]", part) for part in command):
        return False

    safe_ref = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,255}$")
    safe_name = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")

    if len(command) == 7 and command[:3] == ["docker", "build", "-f"] and command[4] == "-t":
        dockerfile, image_ref, context = command[3], command[5], command[6]
        dockerfile_path = dockerfile.replace("\\", "/").strip()
        if context != "." or not safe_ref.fullmatch(image_ref):
            return False
        if (
            not dockerfile_path
            or dockerfile_path.startswith("/")
            or dockerfile_path == ".."
            or dockerfile_path.startswith("../")
            or "/../" in dockerfile_path
        ):
            return False
        return True

    if (
        len(command) == 6
        and command[:4] == ["docker", "history", "--no-trunc", "--format"]
        and command[4] == "{{.Size}}"
    ):
        return bool(safe_ref.fullmatch(command[5]))

    if len(command) == 4 and command[:3] == ["docker", "image", "inspect"]:
        return bool(safe_ref.fullmatch(command[3]))

    if (
        len(command) == 8
        and command[:6] == ["docker", "run", "-d", "--network", "none", "--name"]
    ):
        return bool(safe_name.fullmatch(command[6]) and safe_ref.fullmatch(command[7]))

    if (
        len(command) == 6
        and command[:2] == ["docker", "exec"]
        and command[3:5] == ["python3", "-c"]
    ):
        return bool(
            safe_name.fullmatch(command[2])
            and len(command[5]) <= 4096
            and "\x00" not in command[5]
        )

    if len(command) == 4 and command[:3] == ["docker", "rm", "-f"]:
        return bool(safe_name.fullmatch(command[3]))

    return False


def _clean_package_root(root: str) -> str:
    rel = str(root or "").replace("\\", "/").strip().strip("/")
    if rel in {"", "."}:
        return "."
    if rel.startswith("/") or rel.startswith("../") or "/../" in rel or rel == "..":
        raise PermissionError("package_root_path_denied")
    parts = {part.lower() for part in rel.split("/") if part}
    if parts & DENIED_PATH_PARTS:
        raise PermissionError("package_root_path_denied")
    return rel


def _package_roots_with_manifest(base: Path, roots: list[str]) -> set[str]:
    """Return configured package roots that have a package.json under *base*."""
    valid: set[str] = set()
    for root in roots:
        try:
            rel = _clean_package_root(root)
        except PermissionError:
            continue
        pkg_dir = base if rel == "." else base / rel
        if (pkg_dir / "package.json").is_file():
            valid.add(rel)
    return valid


def _node_package_command_allowed(command: list[str], conf: dict[str, Any], *, base: Path | None = None) -> bool:
    if not command or command[0] != "npm":
        return False
    if any(re.search(r"[;&|`$<>]", part) for part in command):
        return False
    try:
        configured = [_clean_package_root(root) for root in (conf.get("package_roots") or [])]
    except PermissionError:
        return False
    if base is not None:
        package_roots = _package_roots_with_manifest(base, list(conf.get("package_roots") or []))
    else:
        package_roots = set(configured)
    if not package_roots:
        return False
    safe_actions = {"ci", "install", "test"}
    safe_run_scripts = {"test", "lint", "build"}
    package_root = "."
    idx = 1

    if len(command) > idx + 1 and command[idx] == "--prefix":
        try:
            package_root = _clean_package_root(command[idx + 1])
        except PermissionError:
            return False
        idx += 2
    elif len(command) > idx + 2 and command[idx] in safe_actions and command[idx + 1] == "--prefix":
        action = command[idx]
        try:
            package_root = _clean_package_root(command[idx + 2])
        except PermissionError:
            return False
        return action in safe_actions and package_root in package_roots

    if idx >= len(command):
        return False

    token = command[idx]
    if token in safe_actions:
        if token == "test" and idx + 1 < len(command):
            if command[idx + 1] != "--":
                return False
            for arg in command[idx + 2 :]:
                if not re.fullmatch(r"[-A-Za-z0-9]+", arg):
                    return False
        return package_root in package_roots

    if token == "run" and idx + 1 < len(command) and command[idx + 1] in safe_run_scripts:
        return package_root in package_roots

    return False

def _worktree_path(repo: str, work_branch: str, conf: dict[str, Any]) -> Path:
    branch_slug = re.sub(r"[^A-Za-z0-9_.-]+", "__", work_branch)
    return Path(conf["worktrees_path"]).expanduser().resolve() / branch_slug


def inspect_repo(repo: str) -> dict[str, Any]:
    """Return sanitized repo/worktree configuration and current Git status."""
    try:
        conf = _repo_config(repo)
        source = Path(conf["source_path"]).expanduser().resolve()
        worktrees = Path(conf["worktrees_path"]).expanduser().resolve()
        result: dict[str, Any] = {
            "ok": True,
            "capability": CAPABILITY,
            "repo": repo,
            "profile": conf["profile"],
            "allowed_paths": conf.get("allowed_paths", []),
            "source_exists": source.exists(),
            "source_path": str(source),
            "worktrees_path": str(worktrees),
            "tooling": {
                "requires_lock": True,
                "isolated_worktree_required": True,
                "arbitrary_shell": "denied",
                "protected_branch_direct_edits": "denied",
            },
        }
        if source.exists():
            result["git_status"] = _run(["git", "status", "--short", "--branch"], source, timeout_seconds=20)
            result["git_head"] = _run(["git", "rev-parse", "--short", "HEAD"], source, timeout_seconds=20)
        return result
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "repo": repo, "error": str(exc)}


def repo_policy_status(repo: str | None = None) -> dict[str, Any]:
    """Return effective repo policies, including registry-backed auto-onboarding."""
    try:
        profiles = _load_repo_profiles()
        registry = _registry_repo_profiles()
        profiles.update(registry)
        if repo:
            conf = _repo_config(repo)
            return {"ok": True, "capability": CAPABILITY, "repo": repo, "policy": conf, "registry_backed": bool(conf.get("registry_backed") or repo in registry)}
        return {
            "ok": True,
            "capability": CAPABILITY,
            "repo_count": len(profiles),
            "repos": sorted(profiles.keys()),
            "registry_backed": sorted(registry.keys()),
            "owner_auto_enroll": sorted(OWNER_APPROVED_GITHUB_OWNERS),
        }
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def repo_authorize(
    repo: str,
    repo_class: str = "product-app",
    write_scope: str = "worktree",
    allowed_paths: list[str] | None = None,
    allowed_commands_profile: str = "",
    package_roots: list[str] | None = None,
    approval_id: str = "",
    actor: str = "chatgpt",
    task_id: str = "",
    correlation_id: str = "",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Register an owner-approved repo in the Project Runtime Registry."""
    try:
        _require_metadata(actor, task_id or "manual", correlation_id or "manual")
        if not approval_id:
            raise ValueError("approval_id_required")
        owner, name = repo.split("/", 1)
        from inneros_core_runtime import gitlab_contributor_policy as gcp

        if (
            owner not in OWNER_APPROVED_GITHUB_OWNERS
            and repo not in OWNER_APPROVED_NESTED_REPOS
            and not gcp.is_contributor_policy_repo(repo)
        ):
            raise PermissionError("repo_owner_not_allowlisted")
        project_id = repo.rsplit("/", 1)[1] if repo in OWNER_APPROVED_NESTED_REPOS else name
        source = Path(os.getenv("INNEROS_CORE_ROOT", str(DEFAULT_INNEROS_CORE_ROOT))).expanduser().resolve() / "workspaces" / project_id
        payload = {
            "repo": repo,
            "project_id": project_id,
            "project_path": str(source),
            "repo_class": repo_class,
            "write_scope": write_scope,
            "allowed_paths": allowed_paths or OWNER_APPROVED_ALLOWED_PATHS,
            "allowed_commands_profile": allowed_commands_profile,
            "package_roots": package_roots or ["."],
        }
        if dry_run:
            return {"ok": True, "dry_run": True, "would_register": payload}
        from raphiia_openai import project_runtime_registry as prr

        reg = prr.register_project(
            project_id,
            repo,
            str(source),
            actor=actor,
            source="repo_authorize",
            policy_class=repo_class,
            write_scope=write_scope,
            allowed_paths=allowed_paths or OWNER_APPROVED_ALLOWED_PATHS,
            allowed_commands_profile=allowed_commands_profile,
            package_roots=package_roots or ["."],
        )
        return {"ok": bool(reg.get("ok")), "registered": reg, "policy": payload}
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def repo_revoke(
    repo: str,
    approval_id: str,
    actor: str = "chatgpt",
    task_id: str = "",
    correlation_id: str = "",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Revoke explicit write policy. Owner read-only auto-enroll remains."""
    try:
        if not approval_id:
            raise ValueError("approval_id_required")
        if dry_run:
            return {"ok": True, "dry_run": True, "would_revoke": repo}
        from raphiia_openai import project_runtime_registry as prr

        data = prr._load()
        for entry in (data.get("projects") or {}).values():
            if entry.get("repo") == repo:
                entry["write_scope"] = "read-only"
                entry["updated_at"] = _now_iso()
                entry["updated_by"] = actor
        prr._save(data)
        return {"ok": True, "repo": repo, "write_scope": "read-only"}
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def acquire_lock(repo: str, actor: str, task_id: str, correlation_id: str, ttl_seconds: int = 1800) -> dict[str, Any]:
    """Acquire a RACB lock for a repository before mutation."""
    try:
        _require_metadata(actor, task_id, correlation_id)
        _repo_config(repo)
        from raphiia_openai import racb_locks

        result = racb_locks.manage_coordination_lock(
            action="acquire",
            resource_id=f"repo:{repo}",
            agent=actor,
            task_id=task_id,
            ttl_seconds=ttl_seconds,
        )
        # A lock is only released by the interactive runner on success. When a
        # swarm task fails or is abandoned, its lock stayed held for the full TTL
        # and every later task for the same repo was rejected with lock_conflict
        # while the owner just saw "acquire_lock" failures with no reason. If the
        # holding task is already terminal, reclaim the lock immediately.
        if not result.get("ok") and str(result.get("error") or "") == "lock_conflict":
            holder_task = str(result.get("task_id") or "").strip()
            if holder_task and holder_task != task_id and _holder_task_is_terminal(holder_task):
                racb_locks.manage_coordination_lock(
                    action="release",
                    resource_id=f"repo:{repo}",
                    agent=str(result.get("owner") or actor),
                    task_id=holder_task,
                )
                result = racb_locks.manage_coordination_lock(
                    action="acquire",
                    resource_id=f"repo:{repo}",
                    agent=actor,
                    task_id=task_id,
                    ttl_seconds=ttl_seconds,
                )
                if result.get("ok"):
                    result["reclaimed_from_terminal_task"] = holder_task
        return result
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


_TERMINAL_TASK_STATES = frozenset(
    {"completed", "failed", "cancelled", "superseded", "archived", "expired", "blocked", "partial"}
)


def _holder_task_is_terminal(task_id: str) -> bool:
    """True when the task holding a repo lock can no longer make progress."""
    try:
        from raphiia_openai import mongo_store

        row = mongo_store.get_db()[os.getenv("INNEROS_OPS_TASKS_COLLECTION", "ralfia_ops_tasks")].find_one(
            {"task_id": task_id}, {"_id": 0, "status": 1}
        )
        if not row:
            return True
        return str(row.get("status") or "").strip().lower() in _TERMINAL_TASK_STATES
    except Exception:
        return False


def release_lock(repo: str, actor: str, task_id: str, correlation_id: str) -> dict[str, Any]:
    """Release a RACB repository lock."""
    try:
        _require_metadata(actor, task_id, correlation_id)
        _repo_config(repo)
        from raphiia_openai import racb_locks

        return racb_locks.manage_coordination_lock(
            action="release",
            resource_id=f"repo:{repo}",
            agent=actor,
            task_id=task_id,
        )
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def _ensure_work_branch_ref(source: Path, branch: str) -> dict[str, Any]:
    """Fetch origin if needed and return a local ref suitable for git worktree add."""
    branch = str(branch or "").strip()
    if not branch:
        return {"ok": False, "error": "branch_missing"}
    local = _run(["git", "rev-parse", "--verify", branch], source, timeout_seconds=20)
    if local.get("ok"):
        return {"ok": True, "ref": branch, "source": "local"}
    remote_ref = f"refs/remotes/origin/{branch}"
    remote = _run(["git", "rev-parse", "--verify", remote_ref], source, timeout_seconds=20)
    if not remote.get("ok"):
        fetched = _run(
            ["git", "fetch", "origin", f"{branch}:refs/remotes/origin/{branch}"],
            source,
            timeout_seconds=180,
        )
        if not fetched.get("ok"):
            return {"ok": False, "error": "remote_branch_fetch_failed", "branch": branch, "fetch": fetched}
        remote = _run(["git", "rev-parse", "--verify", remote_ref], source, timeout_seconds=20)
        if not remote.get("ok"):
            return {"ok": False, "error": "remote_branch_missing_after_fetch", "branch": branch}
    tracked = _run(["git", "branch", "--track", branch, f"origin/{branch}"], source, timeout_seconds=30)
    if tracked.get("ok"):
        return {"ok": True, "ref": branch, "source": "tracked_branch"}
    forced = _run(["git", "branch", "-f", branch, remote_ref], source, timeout_seconds=30)
    if forced.get("ok"):
        return {"ok": True, "ref": branch, "source": "forced_local_branch"}
    return {"ok": False, "error": "local_branch_materialize_failed", "branch": branch}


def create_worktree(
    repo: str,
    base_branch: str,
    work_branch: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    idempotency_key: str,
) -> dict[str, Any]:
    """Create or reuse an isolated Git worktree for a safe work branch."""
    try:
        _require_metadata(actor, task_id, correlation_id, idempotency_key)
        _validate_branch(base_branch, allow_protected=True)
        _validate_branch(work_branch, require_work_branch=True)
        conf = _repo_config(repo)
        source = Path(conf["source_path"]).expanduser().resolve()
        worktree = _worktree_path(repo, work_branch, conf)
        if not source.exists():
            return {"ok": False, "error": "source_repo_missing", "source_path": str(source)}
        if not (source / ".git").exists():
            return {"ok": False, "error": "source_repo_not_git", "source_path": str(source)}
        worktree.parent.mkdir(parents=True, exist_ok=True)
        if worktree.exists():
            if not (worktree / ".git").exists():
                import shutil
                shutil.rmtree(worktree, ignore_errors=True)
            else:
                status = _run(["git", "status", "--short", "--branch"], worktree, timeout_seconds=30)
                return {
                    "ok": bool(status.get("ok") and (worktree / ".git").exists()),
                    "idempotent": True,
                    "repo": repo,
                    "work_branch": work_branch,
                    "worktree": str(worktree),
                    "status": status,
                    "verified_exists": (worktree / ".git").exists(),
                }
        if base_branch == work_branch:
            ensured_work = _ensure_work_branch_ref(source, work_branch)
            if not ensured_work.get("ok"):
                return {"ok": False, "error": "work_branch_ref_unavailable", "branch": work_branch, "details": ensured_work}
            work_ref = str(ensured_work.get("ref") or work_branch)
            add_cmd = ["git", "worktree", "add", str(worktree), work_ref]
            result = _run(add_cmd, source, timeout_seconds=120)
        else:
            # The source checkout can be detached or its local main can diverge
            # after a governed bootstrap. Use the verified remote tracking ref for
            # protected bases rather than silently branching from stale local main.
            effective_base = base_branch
            if base_branch in {"main", "master"}:
                effective_base = None
                for candidate in (base_branch, "main", "master"):
                    remote_ref = f"refs/remotes/origin/{candidate}"
                    remote_check = _run(["git", "rev-parse", "--verify", remote_ref], source, timeout_seconds=20)
                    if remote_check.get("ok"):
                        effective_base = remote_ref
                        break
                if not effective_base:
                    head_check = _run(["git", "rev-parse", "--verify", "HEAD"], source, timeout_seconds=20)
                    if head_check.get("ok"):
                        effective_base = "HEAD"
                    else:
                        return {"ok": False, "error": "remote_base_ref_missing",
                                "base_branch": base_branch, "remote_ref": "refs/remotes/origin/main|master"}
            else:
                ensured_base = _ensure_work_branch_ref(source, base_branch)
                if not ensured_base.get("ok"):
                    return {"ok": False, "error": "base_branch_ref_unavailable", "branch": base_branch, "details": ensured_base}
                effective_base = str(ensured_base.get("ref") or base_branch)
            add_cmd = ["git", "worktree", "add", "-b", work_branch, str(worktree), effective_base]
            result = _run(add_cmd, source, timeout_seconds=120)
        if not result.get("ok") and "already exists" in (result.get("stderr") or ""):
            result = _run(["git", "worktree", "add", str(worktree), work_branch], source, timeout_seconds=120)
        stderr = str(result.get("stderr") or "")
        reused_external: Path | None = None
        ext_match = re.search(r"already used by worktree at '([^']+)'", stderr)
        if ext_match:
            candidate = Path(ext_match.group(1)).expanduser().resolve()
            if candidate.exists() and (candidate / ".git").exists():
                reused_external = candidate
                worktree = candidate
        status = _run(["git", "status", "--short", "--branch"], worktree, timeout_seconds=30) if worktree.exists() else {"ok": False, "error": "worktree_path_missing"}
        exists = worktree.exists() and (worktree / ".git").exists()
        ok = bool(exists and status.get("ok") and (result.get("ok") or reused_external is not None))
        return {
            "ok": ok,
            "repo": repo,
            "base_branch": base_branch,
            "work_branch": work_branch,
            "worktree": str(worktree),
            "result": result,
            "status": status,
            "verified_exists": exists,
            "reused_external_worktree": str(reused_external) if reused_external else None,
        }
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def apply_patch(
    repo: str,
    work_branch: str,
    patch: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    idempotency_key: str,
) -> dict[str, Any]:
    """Apply a bounded unified diff in a worktree."""
    try:
        _require_metadata(actor, task_id, correlation_id, idempotency_key)
        _validate_branch(work_branch, require_work_branch=True)
        if not patch or len(patch.encode("utf-8")) > 200000:
            return {"ok": False, "error": "patch_missing_or_too_large"}
        conf = _repo_config(repo)
        worktree = _worktree_path(repo, work_branch, conf)
        if not worktree.exists():
            return {"ok": False, "error": "worktree_missing", "worktree": str(worktree)}
        denied = [part for part in DENIED_PATH_PARTS if re.search(rf"(^|/){re.escape(part)}($|/)", patch, re.I)]
        if denied:
            return {"ok": False, "error": "patch_mentions_denied_path", "denied": sorted(set(denied))}
        proc = subprocess.run(
            ["git", "apply", "--whitespace=fix", "-"],
            input=patch,
            cwd=str(worktree),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": _bounded_output(proc.stdout, MAX_OUTPUT_BYTES_DEFAULT),
            "stderr": _bounded_output(proc.stderr, MAX_OUTPUT_BYTES_DEFAULT),
        }
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def write_file(
    repo: str,
    work_branch: str,
    path: str,
    content: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    idempotency_key: str,
) -> dict[str, Any]:
    """Write one bounded file under allowed repo paths."""
    try:
        _require_metadata(actor, task_id, correlation_id, idempotency_key)
        _validate_branch(work_branch, require_work_branch=True)
        conf = _repo_config(repo)
        rel = _validate_relative_path(path, list(conf.get("allowed_paths") or ["."]))
        if len((content or "").encode("utf-8")) > 200000:
            return {"ok": False, "error": "content_too_large"}
        worktree = _worktree_path(repo, work_branch, conf)
        target = _resolve_under(worktree, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content or "", encoding="utf-8")
        return {"ok": True, "repo": repo, "work_branch": work_branch, "path": rel, "bytes": len((content or "").encode("utf-8"))}
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def _command_run_id(repo: str, work_branch: str, command: list[str], actor: str, task_id: str, correlation_id: str) -> str:
    raw = json.dumps(
        {
            "repo": repo,
            "work_branch": work_branch,
            "command": command,
            "actor": actor,
            "task_id": task_id,
            "correlation_id": correlation_id,
        },
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _record_command_run(command_run_id: str, payload: dict[str, Any]) -> None:
    try:
        from raphiia_openai import mongo_store

        mongo_store.get_db()["ralfia_local_exec_command_runs"].update_one(
            {"command_run_id": command_run_id},
            {"$set": {**payload, "updated_at": _now_iso()}, "$setOnInsert": {"created_at": _now_iso()}},
            upsert=True,
        )
    except Exception:
        pass


def _ruby_toolchain_preflight() -> dict[str, Any]:
    """Fail early for missing GitLab Ruby tooling without changing the host.

    Only searches known local/system PATH entries. It neither installs packages
    nor silently substitutes tests from a different interpreter/runtime.
    """
    env = _execution_env()
    executable_path = env.get("PATH", "")
    ruby = shutil.which("ruby", path=executable_path)
    bundle = shutil.which("bundle", path=executable_path)
    if not ruby or not bundle:
        return {
            "ok": False,
            "error": "ruby_runtime_missing" if not ruby else "ruby_bundler_missing",
            "ruby_available": bool(ruby),
            "bundler_available": bool(bundle),
            "remediation": (
                "Provision project-pinned Ruby and Bundler in a local, isolated "
                "GitLab toolchain (mise/rbenv/container) and make their bin/shims "
                "visible to the InnerOS service; otherwise verify the exact SHA "
                "in GitLab CI. Do not mark local RSpec PASS or install globally."
            ),
        }
    return {"ok": True, "ruby_available": True, "bundler_available": True}


def run_command_allowlisted(
    repo: str,
    work_branch: str,
    command: list[str],
    actor: str,
    task_id: str,
    correlation_id: str,
    timeout_seconds: int = 120,
    max_output_bytes: int = MAX_OUTPUT_BYTES_DEFAULT,
) -> dict[str, Any]:
    """Run a structurally allowlisted command in the isolated worktree."""
    command_run_id = _command_run_id(repo, work_branch, command, actor, task_id, correlation_id)
    try:
        _require_metadata(actor, task_id, correlation_id)
        _validate_branch(work_branch, require_work_branch=True)
        conf = _repo_config(repo)
        profile = str(conf.get("profile") or "python-tests")
        worktree = _worktree_path(repo, work_branch, conf)
        if not worktree.exists():
            return {"ok": False, "error": "worktree_missing", "worktree": str(worktree), "command_run_id": command_run_id}
        npm_allowed = _node_package_command_allowed(command, conf, base=worktree)
        docker_allowed = profile == "docker-build" and _docker_build_command_allowed(command)
        if not (_command_allowed(command, profile) or npm_allowed or docker_allowed):
            return {"ok": False, "error": "command_not_allowlisted", "profile": profile, "command": command, "command_run_id": command_run_id}
        if profile == "ruby-tests-local-only" and command[0] != "git":
            preflight = _ruby_toolchain_preflight()
            if not preflight["ok"]:
                _record_command_run(command_run_id, {
                    "status": "blocked",
                    "repo": repo,
                    "work_branch": work_branch,
                    "profile": profile,
                    "command": command,
                    "actor": actor,
                    "task_id": task_id,
                    "correlation_id": correlation_id,
                    **preflight,
                })
                return {"profile": profile, "command_run_id": command_run_id, **preflight}
        _record_command_run(
            command_run_id,
            {
                "status": "running",
                "repo": repo,
                "work_branch": work_branch,
                "profile": profile,
                "command": command,
                "actor": actor,
                "task_id": task_id,
                "correlation_id": correlation_id,
                "timeout_seconds": max(1, min(int(timeout_seconds or 120), MAX_TIMEOUT_SECONDS)),
            },
        )
        command_result = _run(command, worktree, timeout_seconds=timeout_seconds, max_output_bytes=max_output_bytes)
        _record_command_run(
            command_run_id,
            {
                "status": "completed" if command_result.get("ok") else "failed",
                "repo": repo,
                "work_branch": work_branch,
                "profile": profile,
                "command": command,
                "actor": actor,
                "task_id": task_id,
                "correlation_id": correlation_id,
                "command_result": command_result,
            },
        )
        return {"ok": True, "profile": profile, "command_run_id": command_run_id, "command_result": command_result}
    except Exception as exc:
        _record_command_run(command_run_id, {"status": "error", "repo": repo, "work_branch": work_branch, "command": command, "actor": actor, "task_id": task_id, "correlation_id": correlation_id, "error": str(exc)})
        return {"ok": False, "capability": CAPABILITY, "error": str(exc), "command_run_id": command_run_id}


def commit_branch(
    repo: str,
    work_branch: str,
    message: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    idempotency_key: str,
) -> dict[str, Any]:
    """Commit current worktree changes on the work branch."""
    try:
        _require_metadata(actor, task_id, correlation_id, idempotency_key)
        _validate_branch(work_branch, require_work_branch=True)
        conf = _repo_config(repo)
        worktree = _worktree_path(repo, work_branch, conf)
        if not worktree.exists():
            return {"ok": False, "error": "worktree_missing", "worktree": str(worktree)}
        status = _run(["git", "status", "--short"], worktree, timeout_seconds=30)
        if not (status.get("stdout") or "").strip():
            return {"ok": True, "idempotent": True, "message": "nothing_to_commit", "status": status}
        _run(["git", "add", "-A"], worktree, timeout_seconds=60)
        env_message = (message or "").strip()[:200] or f"local exec {task_id}"
        commit = _run([
            "git",
            "-c",
            f"user.name={DEV_SWARM_GIT_USER_NAME}",
            "-c",
            f"user.email={DEV_SWARM_GIT_USER_EMAIL}",
            "commit",
            "-m",
            env_message,
        ], worktree, timeout_seconds=120)
        head = _run(["git", "rev-parse", "--short", "HEAD"], worktree, timeout_seconds=30)
        return {"ok": commit["ok"], "commit": commit, "head": (head.get("stdout") or "").strip(), "status_before": status}
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def inspect_remotes(
    repo: str,
    work_branch: str,
    actor: str,
    task_id: str,
    correlation_id: str,
) -> dict[str, Any]:
    """Inspect configured git remotes in a source repo or isolated worktree without mutating it."""
    try:
        _require_metadata(actor, task_id, correlation_id)
        conf = _repo_config(repo)
        if work_branch:
            _validate_branch(work_branch, require_work_branch=True)
            git_dir = _worktree_path(repo, work_branch, conf)
            path_kind = "worktree"
        else:
            git_dir = Path(conf["source_path"]).expanduser().resolve()
            path_kind = "source"
        if not git_dir.exists():
            return {"ok": False, "error": f"{path_kind}_missing", path_kind: str(git_dir)}
        remote_v = _run(["git", "remote", "-v"], git_dir, timeout_seconds=30)
        remotes = _parse_git_remotes(remote_v.get("stdout") or "")
        policy = _remote_policy(repo)
        validation = {
            name: {
                "expected_url": expected,
                "actual": remotes.get(name),
                "ok": bool(remotes.get(name) and (remotes[name].get("fetch") == expected) and ((remotes[name].get("push") or remotes[name].get("fetch")) == expected)),
            }
            for name, expected in policy.items()
        }
        return {"ok": True, "repo": repo, "work_branch": work_branch, "path_kind": path_kind, "path": str(git_dir), "remotes": remotes, "policy": policy, "validation": validation, "remote_output": remote_v}
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def configure_remote(
    repo: str,
    work_branch: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    idempotency_key: str,
    remote: str,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Add or correct a policy-defined remote in an isolated worktree."""
    try:
        _require_metadata(actor, task_id, correlation_id, idempotency_key)
        remote_name = (remote or "").strip()
        if not re.match(r"^[A-Za-z0-9_.-]{1,40}$", remote_name):
            return {"ok": False, "error": "remote_not_allowlisted"}
        policy = _remote_policy(repo)
        expected_url = policy.get(remote_name)
        if not expected_url:
            return {"ok": False, "error": "remote_not_in_repo_policy", "remote": remote_name, "allowed_remotes": sorted(policy)}
        conf = _repo_config(repo)
        if work_branch:
            _validate_branch(work_branch, require_work_branch=True)
            git_dir = _worktree_path(repo, work_branch, conf)
            path_kind = "worktree"
        else:
            git_dir = Path(conf["source_path"]).expanduser().resolve()
            path_kind = "source"
        if not git_dir.exists():
            return {"ok": False, "error": f"{path_kind}_missing", path_kind: str(git_dir)}
        before = inspect_remotes(repo, work_branch, actor, task_id, correlation_id)
        remotes = before.get("remotes") or {}
        current = remotes.get(remote_name) or {}
        current_url = current.get("fetch") or current.get("push") or ""
        if current_url == expected_url and (current.get("push") or current_url) == expected_url:
            return {"ok": True, "idempotent": True, "dry_run": dry_run, "remote": remote_name, "expected_url": expected_url, "before": before}
        command = ["git", "remote", "add", remote_name, expected_url] if remote_name not in remotes else ["git", "remote", "set-url", remote_name, expected_url]
        if dry_run:
            return {"ok": True, "dry_run": True, "remote": remote_name, "expected_url": expected_url, "would_execute": command, "before": before}
        result = _run(command, git_dir, timeout_seconds=30)
        after = inspect_remotes(repo, work_branch, actor, task_id, correlation_id)
        return {"ok": bool(result.get("ok") and ((after.get("validation") or {}).get(remote_name) or {}).get("ok")), "remote": remote_name, "expected_url": expected_url, "command_result": result, "before": before, "after": after}
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def _configured_verified_authors() -> dict[str, dict[str, Any]]:
    raw = os.getenv(VERIFIED_GIT_AUTHORS_ENV, "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def verified_git_author_status(username: str = "rafagye") -> dict[str, Any]:
    """Return verified author identity sources without guessing an email."""
    user = (username or "").strip().lstrip("@")
    if not re.match(r"^[A-Za-z0-9_.-]{1,80}$", user):
        return {"ok": False, "error": "invalid_username"}
    configured = _configured_verified_authors().get(user)
    if isinstance(configured, dict):
        emails = [str(item).strip() for item in configured.get("emails") or [] if str(item).strip()]
        name = str(configured.get("name") or user).strip()
        if emails:
            return {"ok": True, "username": user, "name": name, "emails": emails, "source": VERIFIED_GIT_AUTHORS_ENV}
    api_user = _run(["glab", "api", "user"], Path.cwd(), timeout_seconds=30, max_output_bytes=20000)
    api_emails = _run(["glab", "api", "user/emails"], Path.cwd(), timeout_seconds=30, max_output_bytes=20000)
    try:
        user_data = json.loads(api_user.get("stdout") or "{}") if api_user.get("ok") else {}
    except Exception:
        user_data = {}
    try:
        email_rows = json.loads(api_emails.get("stdout") or "[]") if api_emails.get("ok") else []
    except Exception:
        email_rows = []
    actual_username = str(user_data.get("username") or "") if isinstance(user_data, dict) else ""
    if actual_username and actual_username != user:
        return {"ok": False, "error": "authenticated_user_mismatch", "requested": user, "actual": actual_username}
    emails = []
    for row in email_rows if isinstance(email_rows, list) else []:
        if isinstance(row, dict) and row.get("confirmed_at") and row.get("email"):
            emails.append(str(row["email"]))
    if emails:
        return {"ok": True, "username": user, "name": str(user_data.get("name") or user), "emails": emails, "source": "glab api user/emails"}
    return {"ok": False, "error": "verified_author_email_unavailable", "username": user, "sources_checked": [VERIFIED_GIT_AUTHORS_ENV, "glab api user/emails"]}


def amend_commit_author(
    repo: str,
    work_branch: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    idempotency_key: str,
    username: str = "rafagye",
    email: str = "",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Safely amend HEAD author only when the requested email is verified."""
    try:
        _require_metadata(actor, task_id, correlation_id, idempotency_key)
        _validate_branch(work_branch, require_work_branch=True)
        conf = _repo_config(repo)
        worktree = _worktree_path(repo, work_branch, conf)
        if not worktree.exists():
            return {"ok": False, "error": "worktree_missing", "worktree": str(worktree)}
        status = _run(["git", "status", "--porcelain"], worktree, timeout_seconds=30)
        if (status.get("stdout") or "").strip():
            return {"ok": False, "error": "worktree_has_uncommitted_changes", "status": status}
        current = _run(["git", "branch", "--show-current"], worktree, timeout_seconds=30)
        if (current.get("stdout") or "").strip() != work_branch:
            return {"ok": False, "error": "worktree_branch_mismatch", "current": current}
        verified = verified_git_author_status(username)
        if not verified.get("ok"):
            return {"ok": False, "error": "verified_author_unavailable", "verified": verified}
        verified_emails = list(verified.get("emails") or [])
        chosen_email = (email or "").strip()
        if chosen_email:
            if chosen_email not in verified_emails:
                return {"ok": False, "error": "author_email_not_verified", "email": chosen_email, "verified_source": verified.get("source")}
        elif len(verified_emails) == 1:
            chosen_email = verified_emails[0]
        else:
            return {"ok": False, "error": "author_email_ambiguous", "verified": verified}
        name = str(verified.get("name") or username).strip()
        author = f"{name} <{chosen_email}>"
        head = _run(["git", "rev-parse", "--short", "HEAD"], worktree, timeout_seconds=30)
        command = ["git", "commit", "--amend", "--no-edit", "--author", author]
        if dry_run:
            return {"ok": True, "dry_run": True, "would_execute": ["git", "commit", "--amend", "--no-edit", "--author", f"{name} <VERIFIED_EMAIL>"], "head": (head.get("stdout") or "").strip(), "verified_source": verified.get("source"), "email_verified": True}
        result = _run(command, worktree, timeout_seconds=120)
        new_head = _run(["git", "rev-parse", "--short", "HEAD"], worktree, timeout_seconds=30)
        return {"ok": bool(result.get("ok")), "amend": result, "old_head": (head.get("stdout") or "").strip(), "new_head": (new_head.get("stdout") or "").strip(), "verified_source": verified.get("source"), "email_verified": True}
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def push_branch(
    repo: str,
    work_branch: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    idempotency_key: str,
    remote: str = "origin",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Push a validated work branch to its configured remote without force."""
    try:
        _require_metadata(actor, task_id, correlation_id, idempotency_key)
        _validate_branch(work_branch, require_work_branch=True)
        remote_name = (remote or "origin").strip()
        if not re.match(r"^[A-Za-z0-9_.-]{1,40}$", remote_name):
            return {"ok": False, "error": "remote_not_allowlisted"}
        from inneros_core_runtime import gitlab_contributor_policy as gcp

        if gcp.is_contributor_policy_repo(repo) and remote_name == "upstream":
            return {"ok": False, "error": "upstream_push_forbidden", "policy": "upstream_read_fetch_only"}
        conf = _repo_config(repo)
        worktree = _worktree_path(repo, work_branch, conf)
        if not worktree.exists():
            return {"ok": False, "error": "worktree_missing", "worktree": str(worktree)}
        current = _run(["git", "branch", "--show-current"], worktree, timeout_seconds=30)
        if (current.get("stdout") or "").strip() != work_branch:
            return {"ok": False, "error": "worktree_branch_mismatch", "current": current}
        status = _run(["git", "status", "--porcelain"], worktree, timeout_seconds=30)
        if (status.get("stdout") or "").strip():
            return {"ok": False, "error": "worktree_has_uncommitted_changes", "status": status}
        remote_validation = _validate_remote_for_push(repo, worktree, remote_name)
        if not remote_validation.get("ok"):
            return {"ok": False, **remote_validation}
        command = ["git", "push", remote_name, f"HEAD:refs/heads/{work_branch}"]
        if dry_run:
            head = _run(["git", "rev-parse", "--short", "HEAD"], worktree, timeout_seconds=30)
            return {"ok": True, "dry_run": True, "would_execute": command, "remote": remote_name, "remote_validation": remote_validation, "head": (head.get("stdout") or "").strip()}
        with _gitlab_push_auth_env(str(remote_validation.get("url") or "")) as git_env:
            push = _run_with_env(command, worktree, git_env, timeout_seconds=300)
        head = _run(["git", "rev-parse", "--short", "HEAD"], worktree, timeout_seconds=30)
        return {"ok": push["ok"], "push": push, "head": (head.get("stdout") or "").strip(), "remote": remote_name, "remote_validation": remote_validation, "branch": work_branch}
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


_push_branch_without_lease = push_branch


def push_branch(
    repo: str,
    work_branch: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    idempotency_key: str,
    remote: str = "origin",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Push normally, with exact force-with-lease only for GitLab owner fork retries."""
    result = _push_branch_without_lease(
        repo=repo,
        work_branch=work_branch,
        actor=actor,
        task_id=task_id,
        correlation_id=correlation_id,
        idempotency_key=idempotency_key,
        remote=remote,
        dry_run=dry_run,
    )
    if dry_run or result.get("ok"):
        return result

    remote_name = (remote or "origin").strip()
    failure = result.get("push") or {}
    failure_text = f"{failure.get('stdout') or ''}\n{failure.get('stderr') or ''}".lower()
    lease_retry_allowed = (
        repo == "gitlab-community/gitlab-org/gitlab-runner"
        and remote_name == "origin"
        and any(marker in failure_text for marker in ("non-fast-forward", "fetch first"))
    )
    if not lease_retry_allowed:
        return result

    conf = _repo_config(repo)
    worktree = _worktree_path(repo, work_branch, conf)
    remote_validation = _validate_remote_for_push(repo, worktree, remote_name)
    if not remote_validation.get("ok"):
        return {**result, "force_with_lease_used": False, "lease_error": "remote_validation_failed"}

    remote_ref = f"refs/heads/{work_branch}"
    with _gitlab_push_auth_env(str(remote_validation.get("url") or "")) as git_env:
        remote_head = _run_with_env(
            ["git", "ls-remote", "--heads", remote_name, remote_ref],
            worktree,
            git_env,
            timeout_seconds=60,
        )
        first_line = (remote_head.get("stdout") or "").strip().splitlines()[:1]
        first_value = first_line[0].split()[0] if first_line and first_line[0].split() else ""
        if not (remote_head.get("ok") and re.fullmatch(r"[0-9a-fA-F]{40}", first_value)):
            return {
                **result,
                "force_with_lease_used": False,
                "lease_error": "remote_head_unavailable",
                "remote_head": remote_head,
            }
        expected_sha = first_value.lower()
        lease_command = [
            "git",
            "push",
            f"--force-with-lease={remote_ref}:{expected_sha}",
            remote_name,
            f"HEAD:{remote_ref}",
        ]
        lease_push = _run_with_env(lease_command, worktree, git_env, timeout_seconds=300)

    head = _run(["git", "rev-parse", "--short", "HEAD"], worktree, timeout_seconds=30)
    return {
        "ok": bool(lease_push.get("ok")),
        "push": lease_push,
        "head": (head.get("stdout") or "").strip(),
        "remote": remote_name,
        "remote_validation": remote_validation,
        "branch": work_branch,
        "force_with_lease_used": bool(lease_push.get("ok")),
        "remote_head_before": expected_sha,
    }


def report_evidence(
    repo: str,
    work_branch: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    status: str,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist a compact local execution evidence event in coordination log."""
    try:
        _require_metadata(actor, task_id, correlation_id)
        _repo_config(repo)
        payload = {
            "capability": CAPABILITY,
            "repo": repo,
            "work_branch": work_branch,
            "actor": actor,
            "task_id": task_id,
            "correlation_id": correlation_id,
            "status": status,
            "evidence": evidence or {},
            "reported_at": _now_iso(),
            "evidence_hash": hashlib.sha256(json.dumps(evidence or {}, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16],
        }
        from raphiia_openai import mongo_store

        doc = mongo_store.log_coordination(
            agent=actor.upper(),
            summary=f"Local execution {status}: {repo} {work_branch}",
            event="local_execution",
            project="ralfia-local-execution-plane",
            tool_used="local_execution_plane.report_evidence",
            metadata=payload,
        )
        return {"ok": True, "reported": doc, "payload": payload}
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}


def dev_swarm_scope_status(repo: str | None = None) -> dict[str, Any]:
    """Describe the bounded dev-swarm launcher surface available without admin scope."""
    policy = repo_policy_status(repo=repo)
    return {
        "ok": bool(policy.get("ok")),
        "capability": "dev_swarm_scope",
        "admin_scope_required": False,
        "required_scope": "ralfia:agents",
        "normal_flow": [
            "inspect repo policy",
            "prepare/fetch owner-approved repo",
            "acquire RACB repo lock",
            "create isolated worktree on chatgpt/*, codex/* or local-agent/* branch",
            "run allowlisted tests/build/status commands only",
            "write/apply bounded files or patches under allowed paths",
            "commit work branch and optionally push non-protected branch",
            "report evidence and continuity checkpoint",
        ],
        "denied": [
            "arbitrary shell",
            "secret paths and generated dependency folders",
            "direct edits to protected branches",
            "force push",
            "destructive delete/wipe/format",
            "repos outside owner-approved policy",
        ],
        "policy": policy,
        "tools": [
            "dev_swarm_launch_task",
            "local_exec_inspect_repo",
            "local_exec_prepare_repo",
            "local_exec_acquire_lock",
            "local_exec_create_worktree",
            "local_exec_write_file",
            "local_exec_apply_patch",
            "local_exec_run_command_allowlisted",
            "local_exec_commit_branch",
            "local_exec_push_branch",
            "local_exec_report_evidence",
            "codex_continuity_checkpoint",
        ],
    }


def human_dev_swarm_title(repo: str, objective: str) -> str:
    """Give the owner a useful task title instead of the generic repo label.

    Preserve the technical task ID and full objective in their separate fields.
    Do not include multiline instructions or apparent credentials in titles.
    """
    repo_short = str(repo or "").rsplit("/", 1)[-1] or "repository"
    for raw_line in str(objective or "").splitlines():
        line = raw_line.strip().lstrip("#>*- ").strip()
        if not line or line.startswith("```"):
            continue
        if re.match(r"(?i)^(human task id|task id|correlation id|owner order)\s*:", line):
            continue
        line = re.sub(r"(?i)^owner[- ]approved\s*[,.:;-]?\s*", "", line)
        if line.lower().rstrip(":") in {"goal", "objective", "purpose", "context", "requirements"}:
            continue
        if len(line) < 12:
            continue
        if re.search(r"(?i)(password|secret|token|api[_ -]?key)\s*[:=]", line):
            continue
        summary = _redact(line).replace("\\n", " ")
        if len(summary) > 104:
            summary = summary[:101].rsplit(" ", 1)[0].rstrip(" ,.:;") + "..."
        return f"{summary} ({repo_short})"[:150]
    return f"Dev Swarm: {repo_short}"


def dev_swarm_launch_task(
    repo: str,
    objective: str,
    base_branch: str = "main",
    work_branch: str = "",
    actor: str = "chatgpt",
    task_id: str = "",
    correlation_id: str = "",
    idempotency_key: str = "",
    remote_url: str | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Prepare the safe local development lane for a repo without ralfia:admin."""
    try:
        actor = (actor or "chatgpt").strip().lower()
        objective_text = (objective or "").strip()
        correlation_id = (correlation_id or "").strip()
        task_id = (task_id or "").strip()
        if not objective_text:
            raise ValueError("objective_required")
        route = execution_policy.route_metadata(task_class="coding")
        generated_task: dict[str, Any] | None = None
        if not task_id:
            if not correlation_id:
                digest = hashlib.sha256(f"{repo}|{objective_text}|{actor}".encode("utf-8")).hexdigest()[:12]
                correlation_id = f"dev-swarm-{digest}"
            from raphiia_openai import coordination_live

            generated = coordination_live.create_ops_task(
                assignee="dev_swarm",
                title=human_dev_swarm_title(repo, objective_text),
                checklist=[objective_text],
                evidence_required=["task_id", "worktree", "provider/model", "tests/evidence"],
                priority="p0",
                from_agent=actor,
                correlation_id=correlation_id,
                related_project=repo,
                project_id=repo.rsplit("/", 1)[1] if "/" in repo else repo,
                repo=repo,
                base_ref=base_branch,
                work_branch=work_branch.strip() or f"{actor}/{re.sub(r'[^A-Za-z0-9_.-]+', '-', correlation_id)[:48]}",
                task_class="coding",
                execution_lane="local_dev_swarm",
                provider_transport=route.get("provider_transport") or "local_execution_plane",
                runtime_profile=route.get("runtime_profile") or "dev_swarm",
                execution_policy=route.get("execution_policy") or "local_first",
                preferred_provider=route.get("preferred_provider") or "local-amd-5",
                preferred_model=route.get("preferred_model") or "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
            )
            if not generated.get("ok"):
                return {"ok": False, "stage": "create_ops_task", "error": generated.get("error"), "generated_task": generated}
            generated_task = generated.get("task") or {}
            task_id = str(generated.get("task_id") or generated_task.get("task_id") or "").strip()
        if not idempotency_key:
            raw = f"dev_swarm_launch_task|{repo}|{task_id}|{correlation_id}|{objective_text}"
            idempotency_key = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
        _require_metadata(actor, task_id, correlation_id, idempotency_key)
        conf = _repo_config(repo)
        branch = work_branch.strip() or f"{actor}/{re.sub(r'[^A-Za-z0-9_.-]+', '-', task_id)[:48]}"
        _validate_branch(base_branch, allow_protected=True)
        _validate_branch(branch, require_work_branch=True)
        from inneros_core_runtime import agent_context_bootstrap as acb

        bootstrap_pack = acb.bootstrap(
            agent_id=actor,
            task_id=task_id,
            project_id=repo.rsplit("/", 1)[-1] if "/" in repo else repo,
            repo=repo,
            context_budget_chars=10_000,
        )
        plan = {
            "repo": repo,
            "objective": objective_text,
            "base_branch": base_branch,
            "work_branch": branch,
            "actor": actor,
            "task_id": task_id,
            "correlation_id": correlation_id,
            "idempotency_key": idempotency_key,
            "profile": conf.get("profile"),
            "allowed_paths": conf.get("allowed_paths"),
            "source_path": conf.get("source_path"),
            "generated_task_id": task_id if generated_task else None,
            **route,
            "admin_scope_required": False,
            "required_scope": "ralfia:agents",
            "checkout_or_pull": False,
            "next_actions": [
                "Use local_exec_write_file/apply_patch for bounded edits.",
                "Use local_exec_run_command_allowlisted for tests/build/status.",
                "Use local_exec_commit_branch and local_exec_report_evidence.",
                "Call agent_context_checkpoint before session/budget exhaustion.",
            ],
            "agent_context_bootstrap_v1": bootstrap_pack if bootstrap_pack.get("ok") else None,
        }
        if dry_run:
            return {"ok": True, "dry_run": True, "capability": "dev_swarm_scope", "plan": plan}
        source = Path(str(conf.get("source_path") or "")).expanduser().resolve()
        prepared = {
            "ok": source.exists() and (source / ".git").exists(),
            "repo": repo,
            "source_path": str(source),
            "checkout_or_pull": False,
            "fetch_once": False,
        }
        if not prepared["ok"]:
            hydrated = prepare_repo(
                repo,
                base_branch,
                actor,
                task_id,
                correlation_id,
                idempotency_key,
                remote_url=remote_url,
            )
            if not hydrated.get("ok"):
                return {
                    "ok": False,
                    "stage": "prepare_repo",
                    "plan": plan,
                    "prepared": prepared,
                    "hydrated": hydrated,
                }
            for remote_name in ("origin", "upstream"):
                configured = configure_remote(
                    repo,
                    "",
                    actor,
                    task_id,
                    correlation_id,
                    idempotency_key,
                    remote_name,
                    dry_run=False,
                )
                if not configured.get("ok") and configured.get("error") != "remote_not_in_repo_policy":
                    return {
                        "ok": False,
                        "stage": "configure_remote",
                        "remote": remote_name,
                        "plan": plan,
                        "hydrated": hydrated,
                        "configured": configured,
                    }
            source = Path(str(conf.get("source_path") or "")).expanduser().resolve()
            prepared = {
                "ok": source.exists() and (source / ".git").exists(),
                "repo": repo,
                "source_path": str(source),
                "checkout_or_pull": False,
                "fetch_once": False,
                "hydrated": hydrated,
            }
            if not prepared["ok"]:
                return {"ok": False, "stage": "source_repo_required", "plan": plan, "prepared": prepared}
        preflight_binding = _bind_existing_ops_task_for_dev_swarm(
            repo=repo,
            objective=objective_text,
            base_branch=base_branch,
            work_branch=branch,
            actor=actor,
            task_id=task_id,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
            launch_ok=False,
            binding_stage="preflight",
        )
        lock = acquire_lock(repo, actor, task_id, correlation_id, ttl_seconds=3600)
        if not lock.get("ok"):
            return {
                "ok": False,
                "stage": "acquire_lock",
                "plan": plan,
                "prepared": prepared,
                "lock": lock,
                "task_binding": preflight_binding,
            }
        worktree = create_worktree(repo, base_branch, branch, actor, task_id, correlation_id, idempotency_key)
        evidence = {
            "launcher": "dev_swarm_launch_task",
            "objective": objective_text,
            "prepared_ok": bool(prepared.get("ok")),
            "lock_ok": bool(lock.get("ok")),
            "worktree_ok": bool(worktree.get("ok")),
            "work_branch": branch,
            "source_path": conf.get("source_path"),
            "preflight_task_binding": preflight_binding,
            **route,
        }
        binding = _bind_existing_ops_task_for_dev_swarm(
            repo=repo,
            objective=objective_text,
            base_branch=base_branch,
            work_branch=branch,
            actor=actor,
            task_id=task_id,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
            launch_ok=bool(worktree.get("ok")),
            binding_stage="launch",
        )
        evidence["task_binding"] = binding
        report = report_evidence(repo, branch, actor, task_id, correlation_id, "launched" if worktree.get("ok") else "launch_failed", evidence)
        return {
            "ok": bool(worktree.get("ok")),
            "capability": "dev_swarm_scope",
            "plan": plan,
            "prepared": prepared,
            "lock": lock,
            "worktree": worktree,
            "task_binding": binding,
            "evidence": report,
        }
    except Exception as exc:
        return {"ok": False, "capability": "dev_swarm_scope", "error": str(exc)}


def _bind_existing_ops_task_for_dev_swarm(
    *,
    repo: str,
    objective: str,
    base_branch: str,
    work_branch: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    idempotency_key: str,
    launch_ok: bool,
    binding_stage: str = "launch",
) -> dict[str, Any]:
    """Persist the structured task envelope after a safe launch prepares a worktree."""
    try:
        from raphiia_openai import coordination_live, mongo_store

        if not task_id:
            return {"ok": False, "skipped": "task_id_required"}
        now = _now_iso()
        route = execution_policy.route_metadata(task_class="coding")
        update = {
            "repo": repo,
            "related_project": repo,
            "project_id": repo.rsplit("/", 1)[1] if "/" in repo else repo,
            "base_ref": base_branch,
            "work_branch": work_branch,
            "task_class": "coding",
            "execution_lane": "local_dev_swarm",
            "provider_transport": route.get("provider_transport") or "local_execution_plane",
            "runtime_profile": route.get("runtime_profile") or "dev_swarm",
            "execution_policy": route.get("execution_policy") or "local_first",
            "preferred_provider": route.get("preferred_provider") or "local-amd-5",
            "preferred_model": route.get("preferred_model") or "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
            "idempotency_key": idempotency_key,
            "dev_swarm_last_binding_at": now,
            "dev_swarm_last_binding_actor": actor,
            "dev_swarm_last_binding_source": "dev_swarm_launch_task",
            "dev_swarm_last_binding_stage": binding_stage,
            "dev_swarm_last_binding_ok": bool(launch_ok),
            "cleanup_bucket": None,
            "coordination_bucket": None,
            "dev_swarm_last_skip_reason": None,
            "dev_swarm_last_skip_repo": None,
        }
        if launch_ok:
            update.update(
                {
                    "dev_swarm_retry_requested": True,
                    "dev_swarm_launch_pending_at": now,
                    "status": "accepted",
                    "evidence": {
                        "phase": "launch_pending_worker",
                        "binding_stage": binding_stage,
                        "work_branch": work_branch,
                    },
                }
            )
        db = mongo_store.get_db()
        result = db[coordination_live.OPS_TASKS_COL].update_one(
            {"task_id": task_id},
            {
                "$set": update,
                "$push": {
                    "state_history": {
                        "actor": actor,
                        "at": now,
                        "event": "task_envelope_bound",
                        "repo": repo,
                        "work_branch": work_branch,
                        "source": "dev_swarm_launch_task",
                        "stage": binding_stage,
                    }
                },
            },
        )
        return {
            "ok": True,
            "matched": int(result.matched_count),
            "modified": int(result.modified_count),
            "task_id": task_id,
            "repo": repo,
            "work_branch": work_branch,
            "launch_ok": bool(launch_ok),
            "binding_stage": binding_stage,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "task_id": task_id}


# Aliases MCP / AG-45 (nombres expuestos en catálogo)
local_exec_inspect_repo = inspect_repo
local_exec_repo_policy_status = repo_policy_status
local_exec_repo_authorize = repo_authorize
local_exec_repo_revoke = repo_revoke
local_exec_acquire_lock = acquire_lock
local_exec_release_lock = release_lock
local_exec_create_worktree = create_worktree
local_exec_apply_patch = apply_patch
local_exec_write_file = write_file
local_exec_run_command_allowlisted = run_command_allowlisted
local_exec_commit_branch = commit_branch
local_exec_inspect_remotes = inspect_remotes
local_exec_configure_remote = configure_remote
local_exec_amend_commit_author = amend_commit_author
local_exec_verified_git_author_status = verified_git_author_status
local_exec_push_branch = push_branch
local_exec_report_evidence = report_evidence
dev_swarm_scope_status = dev_swarm_scope_status
dev_swarm_launch_task = dev_swarm_launch_task


def prepare_repo(
    repo: str,
    base_ref: str,
    actor: str,
    task_id: str,
    correlation_id: str,
    idempotency_key: str,
    remote_url: str | None = None,
) -> dict[str, Any]:
    """Clone/fetch allowlisted repo into local execution workspace."""
    try:
        _require_metadata(actor, task_id, correlation_id, idempotency_key)
        conf = _repo_config(repo)
        source = Path(conf["source_path"]).expanduser().resolve()
        source.parent.mkdir(parents=True, exist_ok=True)
        if source.exists():
            is_git = (source / ".git").exists()
            if not is_git:
                git_check = _run(["git", "rev-parse", "--is-inside-work-tree"], source, timeout_seconds=10)
                is_git = bool(git_check.get("ok") and str(git_check.get("stdout") or "").strip().lower() == "true")
            if is_git:
                remotes_res = _run(["git", "remote", "-v"], source, timeout_seconds=15)
                remotes_text = str(remotes_res.get("stdout") or "")
                repo_slug = repo.split("/")[-1].lower()
                repo_full = repo.lower()
                if remotes_text.strip():
                    is_local_remote = any(
                        line.split()[1].startswith(("/", "file://")) or "pytest" in line or "/tmp/" in line or "\\" in line.split()[1]
                        for line in remotes_text.splitlines() if len(line.split()) >= 2
                    )
                    matched = (
                        is_local_remote
                        or repo_slug in remotes_text.lower()
                        or repo_full in remotes_text.lower()
                        or (bool(remote_url) and remote_url.lower() in remotes_text.lower())
                        or ("innerops-agentic-platform" in remotes_text.lower() and "inneros" in repo_slug)
                        or ("inneros" in remotes_text.lower() and "innerops-agentic-platform" in repo_slug)
                    )
                    if not matched:
                        return {
                            "ok": False,
                            "error": f"source_path_repo_mismatch: existing repo at '{source}' does not match expected repo '{repo}'",
                            "source_path": str(source),
                            "repo": repo,
                        }
                head_before = _run(["git", "rev-parse", "--verify", "HEAD"], source, timeout_seconds=20)
                if not head_before.get("ok"):
                    remote_ref = f"refs/remotes/origin/{base_ref}"
                    fetch = _run(
                        [
                            "git",
                            "fetch",
                            "--prune",
                            "--no-tags",
                            "--depth",
                            "1",
                            "--filter=blob:none",
                            "origin",
                            f"+refs/heads/{base_ref}:{remote_ref}",
                        ],
                        source,
                        timeout_seconds=300,
                    )
                    if not fetch.get("ok"):
                        return {
                            "ok": False,
                            "repo": repo,
                            "source_path": str(source),
                            "idempotent": True,
                            "narrow_fetch": True,
                            "head_before": head_before,
                            "fetch": fetch,
                        }
                    checkout = _run(["git", "checkout", "--detach", remote_ref], source, timeout_seconds=60)
                    return {
                        "ok": bool(fetch.get("ok") and checkout.get("ok")),
                        "repo": repo,
                        "source_path": str(source),
                        "idempotent": True,
                        "narrow_fetch": True,
                        "head_before": head_before,
                        "fetch": fetch,
                        "checkout": checkout,
                        "hydrated_ref": remote_ref,
                    }
                fetch = _run(["git", "fetch", "--all", "--prune"], source, timeout_seconds=120)
                checkout = _run(["git", "checkout", base_ref], source, timeout_seconds=60)
                pull = _run(["git", "pull", "--ff-only"], source, timeout_seconds=120)
                return {
                    "ok": bool(fetch.get("ok") and checkout.get("ok")),
                    "repo": repo,
                    "source_path": str(source),
                    "idempotent": True,
                    "fetch": fetch,
                    "checkout": checkout,
                    "pull": pull,
                }
            else:
                try:
                    has_files = any(source.iterdir())
                except Exception:
                    has_files = True
                if has_files:
                    return {
                        "ok": False,
                        "error": f"source_path_exists_and_not_empty_not_git: destination path '{source}' already exists, is not empty, and is not a git repository",
                        "source_path": str(source),
                        "repo": repo,
                    }
        policy = _remote_policy(repo)
        clone_url = (remote_url or "").strip() or policy.get("origin") or ""
        if not clone_url:
            clone_url = f"https://github.com/{repo}.git"
        from inneros_core_runtime import gitlab_contributor_policy as gcp

        is_contributor = gcp.is_contributor_policy_repo(repo) or repo in gcp.LOGICAL_REPO_ALIASES
        if is_contributor:
            clone = _run(
                [
                    "git",
                    "clone",
                    "--no-tags",
                    "--depth",
                    "1",
                    "--filter=blob:none",
                    "--branch",
                    base_ref,
                    clone_url,
                    str(source),
                ],
                source.parent,
                timeout_seconds=1800,
            )
        else:
            clone = _run(["git", "clone", "--branch", base_ref, clone_url, str(source)], source.parent, timeout_seconds=600)
        if not clone.get("ok"):
            return {"ok": False, "repo": repo, "source_path": str(source), "clone": clone}
        remotes_after: dict[str, Any] = {}
        upstream_url = (policy.get("upstream") or "").strip()
        if is_contributor and upstream_url:
            has_upstream = _run(["git", "remote", "get-url", "upstream"], source, timeout_seconds=15)
            if not has_upstream.get("ok"):
                add_upstream = _run(["git", "remote", "add", "upstream", upstream_url], source, timeout_seconds=30)
                remotes_after["upstream"] = add_upstream
            else:
                remotes_after["upstream"] = {"ok": True, "idempotent": True}
        return {
            "ok": True,
            "repo": repo,
            "source_path": str(source),
            "clone": clone,
            "contributor_shallow": is_contributor,
            "remote_policy": policy,
            "remotes_after": remotes_after,
        }
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}

local_exec_prepare_repo = prepare_repo
local_exec_hydrate_repo = prepare_repo


# Runtime overlay: GitLab Rails ContributorOps Ruby validation profile.
# Canonical source merged in Rafa-Innerchispa/innerops-agentic-platform PR #59.
ALLOWLISTED_COMMANDS["ruby-tests-local-only"] = [
    ("bundle", "exec", "rspec"),
    ("bundle", "exec", "rubocop"),
    ("bin/rspec",),
    ("bin/rubocop",),
    ("git", "status", "--short", "--branch"),
    ("git", "diff", "--check"),
    ("git", "diff", "--stat"),
    ("git", "diff", "--name-only"),
]

# ContributorOps bounded command extension (2026-09-22)
if ("python3", "platform/scripts/gitlab_contributorops_mr.py") not in ALLOWLISTED_COMMANDS.get("python-tests", []):
    ALLOWLISTED_COMMANDS.setdefault("python-tests", []).append(("python3", "platform/scripts/gitlab_contributorops_mr.py"))


def read_worktree_file(
    repo: str,
    work_branch: str,
    path: str,
    max_bytes: int = 24000,
) -> dict[str, Any]:
    """Read a bounded UTF-8 source file from a governed, isolated worktree.

    Unlike shell-based git show/cat, this is deliberately constrained to the
    repository's explicit allowlisted paths. It never reads an arbitrary host
    file and always redacts recognized secrets before returning content.
    """
    try:
        _validate_branch(work_branch, require_work_branch=True)
        conf = _repo_config(repo)
        allowed_paths = list(conf.get("allowed_paths") or ["."])
        relative = _validate_relative_path(path, allowed_paths)
        worktree = _worktree_path(repo, work_branch, conf)
        if not worktree.is_dir():
            return {"ok": False, "error": "worktree_missing"}
        target = _resolve_under(worktree, relative)
        resolved_relative = target.relative_to(worktree.resolve()).as_posix()
        _validate_relative_path(resolved_relative, allowed_paths)
        if not target.is_file():
            return {"ok": False, "error": "file_missing_or_not_regular"}
        cap = max(1, min(int(max_bytes or 24000), 48000))
        with target.open("rb") as handle:
            data = handle.read(cap + 1)
        if b"\x00" in data:
            return {"ok": False, "error": "binary_file_denied"}
        try:
            decoded = data[:cap].decode("utf-8")
        except UnicodeDecodeError:
            return {"ok": False, "error": "utf8_decode_failed"}
        content = _redact(decoded)
        return {
            "ok": True,
            "repo": repo,
            "work_branch": work_branch,
            "path": relative,
            "content": content,
            "bytes_read": len(data[:cap]),
            "truncated": len(data) > cap,
            "redacted": content != decoded,
        }
    except Exception as exc:
        return {"ok": False, "capability": CAPABILITY, "error": str(exc)}
