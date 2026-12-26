"""Persistent background Dev Agent runtime for InnerOS Development Studio.

This is deliberately a thin orchestration layer over the existing OpenCode
server (which already owns the Qwen tool loop) and the existing
``local_execution_plane`` worktree policy.  It adds what was missing for a
Codex-like workflow: durable tasks, isolated worktrees, checkpoints, real
status transitions, retry/cancel, review gates and diff/test evidence.

No auto-push and no main-branch writes.  A task ends in ``review`` and only an
explicit owner action can mark it ``finished``.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import sqlite3
import subprocess
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp

ACTIVE_STATUSES = ("queued", "planning", "editing", "testing", "fixing", "paused_waiting_gpu")
TERMINAL_STATUSES = ("finished", "rejected", "cancelled", "failed")
DEFAULT_REPO = "Rafa-Innerchispa/inneros-local-studio"
ALLOWED_REPOS = {
    "Rafa-Innerchispa/inneros-local-studio": {
        "source": "/home/rlopez/inneros/inneros_core/workspaces/inneros-local-studio",
        "label": "CreatorCore Studio",
    },
    "Rafa-Innerchispa/innerops-agentic-platform": {
        "source": "/home/rlopez/inneros/inneros_core/workspaces/innerops-agentic-platform",
        "label": "InnerOS Platform",
    },
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_title(text: str, fallback: str = "Tarea de desarrollo") -> str:
    one = " ".join(str(text or "").split()).strip()
    return (one[:90] + ("…" if len(one) > 90 else "")) or fallback


def _json_load(value: Any, default: Any) -> Any:
    try:
        return json.loads(value) if value else default
    except Exception:
        return default


def _run(argv: list[str], cwd: Path, timeout: int = 30) -> dict[str, Any]:
    try:
        proc = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return {"ok": proc.returncode == 0, "rc": proc.returncode, "stdout": (proc.stdout or "").strip(), "stderr": (proc.stderr or "").strip()}
    except Exception as exc:
        return {"ok": False, "rc": 1, "stdout": "", "stderr": f"{type(exc).__name__}: {exc}"}


class DevAgentRuntime:
    def __init__(
        self,
        *,
        client: aiohttp.ClientSession,
        upstream: str,
        auth_provider: Callable[[], str],
        db_path: str | Path | None = None,
        workspace_root: str | Path | None = None,
        poll_sec: float = 2.0,
        max_concurrent: int = 1,
        task_timeout_sec: int = 1800,
        logger: Any = None,
    ) -> None:
        self.client = client
        self.upstream = upstream.rstrip("/")
        self.auth_provider = auth_provider
        self.log = logger
        self.poll_sec = max(0.5, float(poll_sec))
        self.max_concurrent = max(1, int(max_concurrent))
        self.task_timeout_sec = max(60, int(task_timeout_sec))
        self.db_path = Path(db_path or os.getenv(
            "INNEROS_DEV_AGENT_DB",
            "/home/rlopez/inneros/inneros_core/var/devstudio_agent_runtime/tasks.sqlite3",
        ))
        self.workspace_root = Path(workspace_root or os.getenv(
            "INNEROS_DEV_AGENT_WORKSPACES",
            "/home/rlopez/inneros/inneros_core/var/devstudio_agent_workspaces",
        ))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self._db_lock = threading.Lock()
        self._db = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._init_db()
        self._worker: asyncio.Task[None] | None = None
        self._stopping = False
        self._active: set[str] = set()
        self._last_error: str | None = None

    # ------------------------------------------------------------------
    # persistence
    # ------------------------------------------------------------------
    def _init_db(self) -> None:
        with self._db_lock:
            # The proxy owns the worker and the MCP gateway may enqueue/read
            # tasks from another process. WAL + busy timeout keep that safe.
            self._db.execute("PRAGMA busy_timeout=10000")
            try:
                self._db.execute("PRAGMA journal_mode=WAL")
            except Exception:
                pass
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                  id TEXT PRIMARY KEY,
                  title TEXT NOT NULL,
                  prompt TEXT NOT NULL,
                  repo TEXT NOT NULL,
                  work_branch TEXT NOT NULL,
                  worktree TEXT NOT NULL,
                  status TEXT NOT NULL,
                  owner TEXT NOT NULL,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  started_at TEXT,
                  completed_at TEXT,
                  approved_at TEXT,
                  rejected_at TEXT,
                  cancelled_at TEXT,
                  session_id TEXT,
                  prompt_sent INTEGER NOT NULL DEFAULT 0,
                  attempts INTEGER NOT NULL DEFAULT 1,
                  outcome TEXT,
                  error TEXT,
                  last_text TEXT,
                  tools_json TEXT NOT NULL DEFAULT '[]',
                  diff_stat TEXT,
                  diff_check TEXT,
                  changed_files_json TEXT NOT NULL DEFAULT '[]',
                  test_evidence_json TEXT NOT NULL DEFAULT '[]',
                  checkpoint_json TEXT NOT NULL DEFAULT '{}',
                  review_note TEXT,
                  message_count INTEGER NOT NULL DEFAULT 0,
                  commit_sha TEXT,
                  commit_message TEXT,
                  published_at TEXT,
                  remote_branch TEXT,
                  pr_url TEXT,
                  diff_patch TEXT
                );
                CREATE TABLE IF NOT EXISTS task_events (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  task_id TEXT NOT NULL,
                  at TEXT NOT NULL,
                  kind TEXT NOT NULL,
                  data_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, id);
                CREATE TABLE IF NOT EXISTS project_memory (
                  repo TEXT PRIMARY KEY,
                  entries_json TEXT NOT NULL DEFAULT '[]',
                  updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS repo_maps (
                  repo TEXT PRIMARY KEY,
                  map_text TEXT NOT NULL,
                  main_sha TEXT,
                  updated_at TEXT NOT NULL
                );
                """
            )
            existing_cols = {row[1] for row in self._db.execute("PRAGMA table_info(tasks)").fetchall()}
            for col, ddl in (
                ("commit_sha", "TEXT"),
                ("commit_message", "TEXT"),
                ("published_at", "TEXT"),
                ("remote_branch", "TEXT"),
                ("pr_url", "TEXT"),
                ("diff_patch", "TEXT"),
            ):
                if col not in existing_cols:
                    self._db.execute(f"ALTER TABLE tasks ADD COLUMN {col} {ddl}")
            self._db.commit()

    def _event(self, task_id: str, kind: str, data: dict[str, Any] | None = None) -> None:
        with self._db_lock:
            self._db.execute(
                "INSERT INTO task_events(task_id, at, kind, data_json) VALUES(?,?,?,?)",
                (task_id, _now(), kind, json.dumps(data or {}, ensure_ascii=False)[:20000]),
            )
            self._db.commit()

    def _row(self, task_id: str) -> dict[str, Any] | None:
        with self._db_lock:
            row = self._db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return self._decode(row) if row else None

    def _decode(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for key in ("tools_json", "changed_files_json", "test_evidence_json", "checkpoint_json"):
            out_key = key[:-5] if key.endswith("_json") else key
            d[out_key] = _json_load(d.get(key), [] if key != "checkpoint_json" else {})
            d.pop(key, None)
        d["prompt_sent"] = bool(d.get("prompt_sent"))
        return d

    def _update(self, task_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return self._row(task_id)
        # Cancellation is a hard gate: an in-flight worker that already loaded
        # the old row must never resurrect a cancelled task.
        if "status" in fields and fields["status"] != "cancelled":
            with self._db_lock:
                cur = self._db.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
            if cur is not None and str(cur["status"]) == "cancelled":
                fields.pop("status", None)
                if not fields:
                    return self._row(task_id)
        for key in ("tools", "changed_files", "test_evidence", "checkpoint"):
            if key in fields:
                fields[key + "_json"] = json.dumps(fields.pop(key), ensure_ascii=False)[:200000]
        fields["updated_at"] = _now()
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = list(fields.values()) + [task_id]
        with self._db_lock:
            self._db.execute(f"UPDATE tasks SET {cols} WHERE id=?", vals)
            self._db.commit()
        return self._row(task_id)

    def _events(self, task_id: str, limit: int = 40) -> list[dict[str, Any]]:
        with self._db_lock:
            rows = self._db.execute(
                "SELECT at, kind, data_json FROM task_events WHERE task_id=? ORDER BY id DESC LIMIT ?",
                (task_id, max(1, min(limit, 200))),
            ).fetchall()
        out = []
        for row in reversed(rows):
            out.append({"at": row["at"], "kind": row["kind"], "data": _json_load(row["data_json"], {})})
        return out

    def _project_memory(self, repo: str, limit: int = 5) -> list[dict[str, Any]]:
        with self._db_lock:
            row = self._db.execute("SELECT entries_json FROM project_memory WHERE repo=?", (repo,)).fetchone()
        entries = _json_load(row["entries_json"], []) if row else []
        return entries[-max(1, min(int(limit), 20)):]

    def get_project_memory(self, repo: str = "", limit: int = 10) -> dict[str, Any]:
        if repo:
            return {"ok": True, "repo": repo, "entries": self._project_memory(repo, limit=limit)}
        with self._db_lock:
            rows = self._db.execute("SELECT repo, entries_json, updated_at FROM project_memory ORDER BY updated_at DESC").fetchall()
        out = []
        for row in rows:
            out.append({"repo": row["repo"], "updated_at": row["updated_at"], "entries": _json_load(row["entries_json"], [])[-max(1, min(int(limit), 20)):]})
        return {"ok": True, "projects": out}

    def _build_repo_map(self, repo: str) -> dict[str, Any]:
        source = Path(ALLOWED_REPOS[repo]["source"])
        if not source.exists():
            return {"ok": False, "error": "source_repo_missing"}
        files_res = _run(["git", "ls-files"], source, timeout=40)
        paths = [p for p in (files_res.get("stdout") or "").splitlines() if p]
        if not paths:
            return {"ok": False, "error": "repo_map_no_files", "detail": files_res.get("stderr")}
        dir_counts = Counter(p.split("/", 1)[0] for p in paths if "/" in p)
        top_lines = [f"{d}/ ({n} files)" for d, n in dir_counts.most_common(18)]
        root_files = [p for p in paths if "/" not in p][:30]
        key_candidates = [
            "README.md", "platform/README.md", "studio/README.md", "package.json",
            "platform/package.json", "pyproject.toml", "platform/pyproject.toml",
            "requirements.txt", "platform/requirements.txt", "AGENTS.md", "AGENT_CONTRACT.md",
        ]
        path_set = set(paths)
        keys = [k for k in key_candidates if k in path_set]
        main_ref = "refs/remotes/origin/main"
        has_main = _run(["git", "rev-parse", "--verify", main_ref], source, timeout=10).get("ok")
        ref = main_ref if has_main else "HEAD"
        sha = (_run(["git", "rev-parse", "--short", ref], source, timeout=10).get("stdout") or "").strip()
        log = _run(["git", "log", "-6", "--oneline", ref], source, timeout=15)
        log_lines = (log.get("stdout") or "").splitlines()
        lines = [
            f"Repo: {repo}",
            f"Ref: {ref} @ {sha}",
            f"Tracked files: {len(paths)}",
            "Top-level directories:",
            *[f"  {x}" for x in top_lines],
            "Root files: " + (", ".join(root_files) if root_files else "(none)"),
            "Key files: " + (", ".join(keys) if keys else "(none detected)"),
            "Recent commits:",
            *[f"  {x}" for x in log_lines],
        ]
        return {"ok": True, "map_text": "\n".join(lines)[:8000], "main_sha": sha, "files_count": len(paths)}

    def get_repo_map(self, *, repo: str = DEFAULT_REPO, refresh: bool = False) -> dict[str, Any]:
        if repo not in ALLOWED_REPOS:
            return {"ok": False, "error": "repo_not_allowed", "allowed": list(ALLOWED_REPOS)}
        now = _now()
        if not refresh:
            with self._db_lock:
                row = self._db.execute("SELECT map_text, main_sha, updated_at FROM repo_maps WHERE repo=?", (repo,)).fetchone()
            if row:
                try:
                    age = time.time() - _iso_to_ts(row["updated_at"])
                except Exception:
                    age = 10**9
                if age < 3600:
                    return {"ok": True, "repo": repo, "map": row["map_text"], "main_sha": row["main_sha"], "updated_at": row["updated_at"], "cached": True}
        built = self._build_repo_map(repo)
        if not built.get("ok"):
            return built
        with self._db_lock:
            self._db.execute(
                "INSERT INTO repo_maps(repo, map_text, main_sha, updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(repo) DO UPDATE SET map_text=excluded.map_text, main_sha=excluded.main_sha, updated_at=excluded.updated_at",
                (repo, built["map_text"], built["main_sha"], now),
            )
            self._db.commit()
        return {"ok": True, "repo": repo, "map": built["map_text"], "main_sha": built["main_sha"], "updated_at": now, "cached": False}

    def cleanup_worktrees(self, *, keep_last: int = 20, max_age_days: float = 14.0, dry_run: bool = True) -> dict[str, Any]:
        """Safely prune old, clean, terminal DevStudio worktrees only.

        Never touches other agents' worktrees, active tasks, dirty worktrees,
        or branches. Uses git worktree remove without --force.
        """
        keep_last = max(1, min(int(keep_last), 200))
        max_age_days = max(0.0, float(max_age_days))
        with self._db_lock:
            rows = self._db.execute(
                "SELECT * FROM tasks WHERE worktree LIKE ? ORDER BY created_at DESC",
                ("%local-agent__devstudio-dev_%",),
            ).fetchall()
        tasks = [self._decode(r) for r in rows]
        protected = {t["id"] for t in tasks[:keep_last]}
        now = time.time()
        candidates: list[dict[str, Any]] = []
        removed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for t in tasks:
            if t["id"] in protected:
                skipped.append({"task_id": t["id"], "reason": "recent_keep_last"})
                continue
            if t["status"] in ACTIVE_STATUSES:
                skipped.append({"task_id": t["id"], "reason": "active"})
                continue
            age_days = (now - _iso_to_ts(str(t.get("created_at") or ""))) / 86400.0
            if age_days < max_age_days:
                skipped.append({"task_id": t["id"], "reason": "too_new", "age_days": round(age_days, 3)})
                continue
            wt = Path(str(t.get("worktree") or ""))
            if not wt.exists():
                skipped.append({"task_id": t["id"], "reason": "already_missing"})
                continue
            if not wt.name.startswith("local-agent__devstudio-dev_") or "local-agent__devstudio-dev_" not in str(wt):
                skipped.append({"task_id": t["id"], "reason": "outside_devstudio_namespace"})
                continue
            dirty = _run(["git", "status", "--porcelain"], wt, timeout=20)
            if not dirty.get("ok") or (dirty.get("stdout") or "").strip():
                skipped.append({"task_id": t["id"], "reason": "dirty_worktree"})
                continue
            item = {"task_id": t["id"], "status": t["status"], "worktree": str(wt), "age_days": round(age_days, 3)}
            candidates.append(item)
            if not dry_run:
                source = Path(ALLOWED_REPOS[t["repo"]]["source"])
                rm = _run(["git", "worktree", "remove", str(wt)], source, timeout=60)
                if rm.get("ok"):
                    removed.append(item)
                    self._event(t["id"], "worktree_cleaned", {"worktree": str(wt), "dry_run": False})
                else:
                    skipped.append({"task_id": t["id"], "reason": "worktree_remove_failed", "detail": (rm.get("stderr") or rm.get("stdout") or "")[:200]})
        return {
            "ok": True, "dry_run": bool(dry_run), "keep_last": keep_last, "max_age_days": max_age_days,
            "candidates": candidates, "removed": removed, "skipped": skipped[:80],
        }

    def _record_project_memory(self, task: dict[str, Any], *, status: str, outcome: Any, git: dict[str, Any], last_text: str, test_evidence: list[Any]) -> None:
        repo = str(task.get("repo") or "")
        if not repo:
            return
        entry = {
            "task_id": task["id"],
            "title": task.get("title") or "",
            "status": status,
            "outcome": outcome,
            "changed_files": (git.get("changed_files") or [])[:30],
            "diff_stat": (git.get("diff_stat") or "")[:1200],
            "tests_count": len(test_evidence or []),
            "last_text": (last_text or "")[-800:],
            "at": _now(),
        }
        with self._db_lock:
            row = self._db.execute("SELECT entries_json FROM project_memory WHERE repo=?", (repo,)).fetchone()
            entries = _json_load(row["entries_json"], []) if row else []
            entries.append(entry)
            entries = entries[-8:]
            self._db.execute(
                "INSERT INTO project_memory(repo, entries_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(repo) DO UPDATE SET entries_json=excluded.entries_json, updated_at=excluded.updated_at",
                (repo, json.dumps(entries, ensure_ascii=False), _now()),
            )
            self._db.commit()

    # ------------------------------------------------------------------
    # public operations
    # ------------------------------------------------------------------
    def create_task(self, *, prompt: str, repo: str = DEFAULT_REPO, owner: str = "owner", title: str | None = None) -> dict[str, Any]:
        prompt = str(prompt or "").strip()
        if not prompt:
            return {"ok": False, "error": "prompt_required"}
        if len(prompt) > 8000:
            return {"ok": False, "error": "prompt_too_long_max_8000"}
        repo = (repo or DEFAULT_REPO).strip()
        if repo not in ALLOWED_REPOS:
            return {"ok": False, "error": "repo_not_allowed", "allowed": list(ALLOWED_REPOS)}
        task_id = "dev_" + secrets.token_hex(6)
        branch = f"local-agent/devstudio-{task_id}"
        wt = self._create_worktree(repo, branch, task_id, owner)
        if not wt.get("ok"):
            return {"ok": False, "error": "worktree_create_failed", "detail": wt}
        now = _now()
        row = {
            "id": task_id, "title": _safe_title(title or prompt), "prompt": prompt,
            "repo": repo, "work_branch": branch, "worktree": str(wt["worktree"]),
            "status": "queued", "owner": owner, "created_at": now, "updated_at": now,
        }
        cols = ", ".join(row)
        qs = ", ".join("?" for _ in row)
        with self._db_lock:
            self._db.execute(f"INSERT INTO tasks({cols}) VALUES({qs})", list(row.values()))
            self._db.commit()
        self._event(task_id, "created", {"repo": repo, "worktree": row["worktree"], "branch": branch})
        self._event(task_id, "worktree_created", {"path": row["worktree"], "branch": branch})
        return {"ok": True, "task": self.get_task(task_id)}

    def list_tasks(self, *, limit: int = 30, status: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        with self._db_lock:
            if status:
                rows = self._db.execute("SELECT * FROM tasks WHERE status=? ORDER BY created_at DESC LIMIT ?", (status, limit)).fetchall()
            else:
                rows = self._db.execute("SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for row in rows:
            t = self._decode(row)
            out.append({
                "id": t["id"], "title": t["title"], "status": t["status"], "repo": t["repo"],
                "work_branch": t["work_branch"], "created_at": t["created_at"], "updated_at": t["updated_at"],
                "completed_at": t.get("completed_at"), "approved_at": t.get("approved_at"),
                "last_text": (t.get("last_text") or "")[:1200], "diff_stat": t.get("diff_stat") or "",
                "tool_count": len(t.get("tools") or []), "attempts": t.get("attempts") or 1,
                "error": t.get("error"), "outcome": t.get("outcome"),
            })
        return out

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        t = self._row(task_id)
        if not t:
            return None
        t["events"] = self._events(task_id, 60)
        return t

    def cancel_task(self, task_id: str, *, note: str = "", actor: str = "owner") -> dict[str, Any]:
        t = self._row(task_id)
        if not t:
            return {"ok": False, "error": "task_not_found"}
        if t["status"] in ("finished", "rejected", "cancelled"):
            return {"ok": True, "task": self.get_task(task_id), "idempotent": True}
        self._update(task_id, status="cancelled", cancelled_at=_now(), review_note=note[:500])
        self._event(task_id, "cancelled", {"actor": actor, "note": note[:300]})
        return {"ok": True, "task": self.get_task(task_id)}

    def approve_task(self, task_id: str, *, note: str = "", actor: str = "owner") -> dict[str, Any]:
        t = self._row(task_id)
        if not t:
            return {"ok": False, "error": "task_not_found"}
        if t["status"] != "review":
            return {"ok": False, "error": "task_not_in_review", "status": t["status"]}
        # Approval is the local commit gate. It commits only real changed
        # files in the isolated worktree/branch; it NEVER pushes to GitHub.
        commit_sha = None
        commit_message = None
        git = self._git_evidence(t["worktree"])
        changed = [p for p in (git.get("changed_files") or []) if p]
        if changed:
            wt = Path(t["worktree"])
            add = _run(["git", "add", "--", *changed], wt, timeout=60)
            if not add.get("ok"):
                return {"ok": False, "error": "approve_stage_failed", "detail": (add.get("stderr") or add.get("stdout") or "")[:400]}
            commit_message = f"devstudio: {t['title'][:72]} ({task_id})"
            commit = _run(
                ["git", "-c", "user.name=InnerOS Dev Agent", "-c", "user.email=dev-agent@inneros.local",
                 "commit", "-m", commit_message],
                wt, timeout=90,
            )
            if not commit.get("ok"):
                return {"ok": False, "error": "approve_commit_failed", "detail": (commit.get("stderr") or commit.get("stdout") or "")[:400]}
            rev = _run(["git", "rev-parse", "HEAD"], wt, timeout=15)
            commit_sha = (rev.get("stdout") or "").strip()[:64] or None
        self._update(
            task_id, status="finished", approved_at=_now(), review_note=note[:500],
            commit_sha=commit_sha, commit_message=commit_message,
        )
        self._event(task_id, "approved", {
            "actor": actor, "note": note[:300], "commit_sha": commit_sha,
            "commit_message": commit_message, "pushed": False,
        })
        return {"ok": True, "task": self.get_task(task_id)}

    def reject_task(self, task_id: str, *, note: str = "", actor: str = "owner") -> dict[str, Any]:
        t = self._row(task_id)
        if not t:
            return {"ok": False, "error": "task_not_found"}
        if t["status"] not in ("review", "failed"):
            return {"ok": False, "error": "task_not_reviewable", "status": t["status"]}
        self._update(task_id, status="rejected", rejected_at=_now(), review_note=note[:500])
        self._event(task_id, "rejected", {"actor": actor, "note": note[:300]})
        return {"ok": True, "task": self.get_task(task_id)}

    def retry_task(self, task_id: str, *, note: str = "", actor: str = "owner") -> dict[str, Any]:
        t = self._row(task_id)
        if not t:
            return {"ok": False, "error": "task_not_found"}
        if t["status"] in ("queued", "planning", "editing", "testing", "fixing"):
            return {"ok": False, "error": "task_already_active", "status": t["status"]}
        # A retry gets a fresh OpenCode session but keeps the same isolated
        # worktree, so previous edits are visible to the next attempt.
        self._update(
            task_id, status="queued", session_id=None, prompt_sent=0,
            attempts=int(t.get("attempts") or 1) + 1, error=None, outcome=None,
            completed_at=None, approved_at=None, rejected_at=None, cancelled_at=None,
            review_note=note[:500],
        )
        self._event(task_id, "retry_queued", {"actor": actor, "attempt": int(t.get("attempts") or 1) + 1})
        return {"ok": True, "task": self.get_task(task_id)}

    def publish_task(self, task_id: str, *, note: str = "", actor: str = "owner", create_pr: bool = False) -> dict[str, Any]:
        """Explicitly publish an approved local branch; never merges to main.

        This is intentionally a separate action from approve. It pushes only
        the isolated local-agent branch and optionally opens a draft PR.
        """
        t = self._row(task_id)
        if not t:
            return {"ok": False, "error": "task_not_found"}
        if t["status"] != "finished":
            return {"ok": False, "error": "task_not_finished", "status": t["status"]}
        branch = str(t.get("work_branch") or "")
        if not branch.startswith("local-agent/devstudio-") or branch in {"main", "master"}:
            return {"ok": False, "error": "branch_not_publishable", "branch": branch}
        if not t.get("commit_sha"):
            return {"ok": False, "error": "no_local_commit"}
        wt = Path(str(t.get("worktree") or ""))
        if not wt.exists():
            return {"ok": False, "error": "worktree_missing"}
        current = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], wt, timeout=15)
        if (current.get("stdout") or "").strip() != branch:
            return {"ok": False, "error": "branch_mismatch", "expected": branch, "actual": current.get("stdout")}
        push = _run(["git", "push", "-u", "origin", branch], wt, timeout=120)
        if not push.get("ok"):
            return {"ok": False, "error": "push_failed", "detail": (push.get("stderr") or push.get("stdout") or "")[:500]}
        remote_sha = _run(["git", "rev-parse", "HEAD"], wt, timeout=15).get("stdout", "").strip()
        pr_url = None
        pr_error = None
        if create_pr:
            gh = shutil.which("gh")
            if not gh:
                pr_error = "gh_not_installed"
            else:
                title = f"devstudio: {t['title'][:72]}"
                body = (
                    f"Tarea `{task_id}` aprobada en InnerOS Development Studio.\n\n"
                    f"- Rama: `{branch}`\n- Commit: `{remote_sha}`\n"
                    f"- Evidencia: diff y pruebas en la tarea; no se modificó main.\n"
                    f"- Nota: {note[:400]}\n"
                )
                pr = _run(
                    [gh, "pr", "create", "--repo", t["repo"], "--base", "main", "--head", branch,
                     "--title", title, "--body", body, "--draft"],
                    wt, timeout=90,
                )
                if pr.get("ok"):
                    import re as _re
                    m = _re.search(r"https://github\.com/\S+", pr.get("stdout") or "")
                    pr_url = m.group(0) if m else (pr.get("stdout") or "").strip().splitlines()[-1] if (pr.get("stdout") or "").strip() else None
                else:
                    pr_error = (pr.get("stderr") or pr.get("stdout") or "pr_create_failed")[:400]
        self._update(
            task_id, published_at=_now(), remote_branch=branch, pr_url=pr_url,
            review_note=(note or t.get("review_note") or "")[:500],
        )
        self._event(task_id, "published", {
            "actor": actor, "branch": branch, "remote": "origin", "commit_sha": remote_sha,
            "pr_url": pr_url, "pr_error": pr_error, "merged_to_main": False,
        })
        return {
            "ok": pr_error is None, "task": self.get_task(task_id),
            "published": True, "remote_branch": branch, "commit_sha": remote_sha,
            "pr_url": pr_url, **({"error": "pr_create_failed", "detail": pr_error} if pr_error else {}),
        }

    # ------------------------------------------------------------------
    # worktree + git evidence
    # ------------------------------------------------------------------
    def _create_worktree(self, repo: str, branch: str, task_id: str, owner: str) -> dict[str, Any]:
        source = Path(ALLOWED_REPOS[repo]["source"])
        if not source.exists():
            return {"ok": False, "error": "source_repo_missing", "source": str(source)}
        # Refresh only the remote tracking ref; never checkout/pull in the
        # source checkout (other worktrees may depend on it).
        _run(["git", "fetch", "--prune", "--no-tags", "origin", "+refs/heads/main:refs/remotes/origin/main"], source, timeout=90)
        try:
            from inneros_core_runtime import local_execution_plane as lep  # type: ignore
            res = lep.create_worktree(
                repo, "main", branch, actor=owner, task_id=task_id,
                correlation_id=f"devstudio:{task_id}", idempotency_key=f"devstudio:{task_id}",
            )
            if res.get("ok") and res.get("worktree"):
                return {"ok": True, "worktree": res["worktree"], "via": "local_execution_plane"}
            last_error = res
        except Exception as exc:
            last_error = {"error": f"{type(exc).__name__}: {exc}"}
        # Safe fallback if the platform module is unavailable in this process.
        wt = self.workspace_root / task_id / repo.split("/")[-1]
        wt.parent.mkdir(parents=True, exist_ok=True)
        ref = "refs/remotes/origin/main"
        if not _run(["git", "rev-parse", "--verify", ref], source, timeout=15).get("ok"):
            ref = "HEAD"
        add = _run(["git", "worktree", "add", "-b", branch, str(wt), ref], source, timeout=120)
        if add.get("ok") and wt.exists():
            return {"ok": True, "worktree": str(wt), "via": "git_worktree_fallback"}
        return {"ok": False, "error": "worktree_create_failed", "detail": {"lep": last_error, "git": add}}

    def _git_evidence(self, worktree: str) -> dict[str, Any]:
        wt = Path(worktree)
        if not wt.exists():
            return {"diff_stat": "", "diff_check": "worktree_missing", "changed_files": []}
        # Some legacy repos have CRLF blobs plus eol=lf attributes; ignore
        # line-ending-only noise so review evidence is about real edits.
        stat = _run(["git", "diff", "HEAD", "--stat", "--ignore-cr-at-eol"], wt)
        numstat = _run(["git", "diff", "HEAD", "--ignore-cr-at-eol", "--numstat"], wt)
        tracked_changed = []
        for line in (numstat.get("stdout") or "").splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and parts[2].strip():
                tracked_changed.append(parts[2].strip())
        untracked = set((_run(["git", "ls-files", "--others", "--exclude-standard"], wt).get("stdout") or "").splitlines())
        changed = sorted(p for p in (set(tracked_changed) | untracked) if p)
        if tracked_changed:
            check = _run(["git", "diff", "HEAD", "--ignore-cr-at-eol", "--check", "--", *tracked_changed], wt)
        else:
            check = {"ok": True, "stdout": "", "stderr": ""}
        patch = _run(["git", "diff", "HEAD", "--ignore-cr-at-eol", "--no-color"], wt, timeout=30)
        patch_text = (patch.get("stdout") or "")[:40000]
        for rel in sorted(untracked):
            if len(patch_text) >= 48000:
                break
            new_file = _run(["git", "diff", "--no-index", "--no-color", "--", "/dev/null", rel], wt, timeout=15)
            chunk = (new_file.get("stdout") or "")[:12000]
            if chunk:
                patch_text += ("\n" if patch_text else "") + chunk
        patch_text = patch_text[:50000]
        diff_stat = (stat.get("stdout") or "")[-4000:]
        if untracked:
            diff_stat = (diff_stat + ("\n" if diff_stat else "") + "Sin seguimiento: " + ", ".join(sorted(untracked)))[:4000]
        return {
            "diff_stat": diff_stat,
            "diff_check": (check.get("stdout") or check.get("stderr") or ("ok" if check.get("ok") else "diff_check_failed"))[-2000:],
            "changed_files": changed[:100],
            "diff_patch": patch_text,
        }

    # ------------------------------------------------------------------
    # OpenCode worker
    # ------------------------------------------------------------------
    def _prompt_for_agent(self, t: dict[str, Any]) -> str:
        prior = t.get("checkpoint") if isinstance(t.get("checkpoint"), dict) else {}
        prior_text = str(prior.get("last_text") or "").strip()[-1500:]
        prior_block = ""
        if prior_text:
            prior_block = (
                "\nCONTEXTO DEL INTENTO ANTERIOR (resumen; el worktree puede contener cambios ya hechos):\n"
                f"{prior_text}\n"
            )
        memory = self._project_memory(str(t.get("repo") or ""), limit=4)
        memory_block = ""
        if memory:
            lines = []
            for e in memory:
                lines.append(
                    f"- {e.get('task_id')} [{e.get('status')}] {str(e.get('title') or '')[:100]}: "
                    f"{(e.get('last_text') or '').replace(chr(10), ' ')[:260]}"
                )
            memory_block = (
                "\nCONTEXTO OBLIGATORIO — MEMORIA RECIENTE DEL PROYECTO (ya está incluida en este mensaje; "
                "úsala directamente sin buscar archivos para recordarla; no repetir errores):\n"
                + "\n".join(lines) + "\n"
            )
        repo_map_res = self.get_repo_map(repo=str(t.get("repo") or DEFAULT_REPO), refresh=False)
        repo_map_block = ""
        if repo_map_res.get("ok"):
            repo_map_block = (
                "\nMAPA PERSISTENTE DEL REPOSITORIO (resumen cacheado; usa read/shell para detalles):\n"
                + str(repo_map_res.get("map") or "")[:3500] + "\n"
            )
        return (
            "Eres el agente de desarrollo local de InnerOS (Qwen3-Coder), trabajando como Codex.\n"
            "Tu método: explorar -> planificar -> editar -> probar -> corregir -> resumir con evidencia.\n"
            f"Repositorio aislado (worktree): {t['worktree']}\n"
            f"Rama de trabajo: {t['work_branch']}\n\n"
            f"OBJETIVO DEL USUARIO:\n{t['prompt']}\n\n"
            f"{prior_block}"
            f"{memory_block}"
            f"{repo_map_block}"
            "REGLAS OBLIGATORIAS:\n"
            "1. Trabaja únicamente dentro de este worktree; no salgas de él.\n"
            "2. No hagas push, no cambies de rama y no toques main.\n"
            "3. No leas ni escribas secretos (.env, tokens, claves privadas).\n"
            "4. Inspecciona el código existente antes de editar; reutiliza lo que ya hay.\n"
            "5. Ejecuta pruebas relevantes y corrige hasta que pasen.\n"
            "6. Si el repo muestra ruido de CRLF, usa `git diff --ignore-cr-at-eol --stat` para ver solo cambios reales.\n"
            "7. Al terminar responde con: resumen breve, archivos modificados, comandos ejecutados y resultado de pruebas."
        )

    def _headers(self) -> dict[str, str]:
        # OpenCode may gzip its response; the shared proxy client disables
        # auto-decompression, so ask for identity to keep JSON parseable.
        return {
            "Authorization": self.auth_provider(), "Content-Type": "application/json",
            "Origin": self.upstream, "Accept-Encoding": "identity",
        }

    async def _http_json(self, method: str, path: str, payload: dict[str, Any] | None = None, timeout: float = 30) -> tuple[int, dict[str, Any]]:
        async with self.client.request(
            method, self.upstream + path, headers=self._headers(), json=payload,
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            raw = await resp.read()
            if not raw:
                return resp.status, {}
            try:
                body = json.loads(raw.decode("utf-8"))
            except Exception:
                body = {"raw": raw[:1000].decode("utf-8", errors="replace")}
            return resp.status, body if isinstance(body, dict) else {"data": body}

    async def _create_session(self, t: dict[str, Any]) -> tuple[str | None, str | None]:
        try:
            status, body = await self._http_json("POST", "/api/session", {"title": t["title"], "location": {"directory": t["worktree"]}})
            if status != 200:
                return None, f"session_create_http_{status}"
            sid = str(((body.get("data") or {}).get("id")) or "")
            if not sid.startswith("ses_"):
                return None, "session_id_missing"
            return sid, None
        except Exception as exc:
            return None, f"session_create_{type(exc).__name__}"

    async def _dispatch_prompt(self, t: dict[str, Any]) -> dict[str, Any]:
        sid = t.get("session_id")
        if not sid:
            sid, err = await self._create_session(t)
            if not sid:
                return {"ok": False, "transient": True, "error": err or "session_create_failed"}
            fresh = self._row(t["id"])
            if not fresh or fresh.get("status") == "cancelled":
                return {"ok": False, "cancelled": True, "error": "task_cancelled"}
            self._update(t["id"], session_id=sid, started_at=_now(), status="planning")
            self._event(t["id"], "session_created", {"session_id": sid})
            t = self._row(t["id"]) or t
        fresh = self._row(t["id"])
        if not fresh or fresh.get("status") == "cancelled":
            return {"ok": False, "cancelled": True, "error": "task_cancelled"}
        try:
            status, body = await self._http_json("POST", f"/api/session/{sid}/prompt", {"text": self._prompt_for_agent(t)}, timeout=90)
        except Exception as exc:
            return {"ok": False, "transient": True, "error": f"prompt_dispatch_{type(exc).__name__}"}
        if status != 200:
            transient = status in {429, 500, 502, 503, 504}
            return {"ok": False, "transient": transient, "error": f"prompt_dispatch_http_{status}"}
        self._update(t["id"], prompt_sent=1, status="planning", error=None)
        self._event(t["id"], "prompt_dispatched", {"session_id": sid})
        return {"ok": True, "session_id": sid}

    def _parse_messages(self, messages: list[Any]) -> dict[str, Any]:
        texts: list[str] = []
        tools: list[dict[str, Any]] = []
        test_evidence: list[dict[str, Any]] = []
        done = False
        outcome = None
        saw_edit = False
        saw_test = False
        ordered = sorted(
            [m for m in messages if isinstance(m, dict)],
            key=lambda m: int(((m.get("time") or {}).get("created") or 0)),
        )
        for m in ordered:
            if not isinstance(m, dict):
                continue
            if m.get("type") == "idle":
                done = True
                outcome = m.get("outcome")
            elif m.get("type") == "assistant":
                for part in m.get("content") or []:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "text" and str(part.get("text") or "").strip():
                        texts.append(str(part.get("text")))
                    elif part.get("type") == "tool":
                        name = str(part.get("name") or "tool")
                        state = part.get("state") or {}
                        inp = state.get("input") if isinstance(state, dict) else {}
                        inp_text = json.dumps(inp, ensure_ascii=False) if inp is not None else ""
                        low_name = name.lower()
                        if any(k in low_name for k in ("edit", "write", "patch", "apply", "create")):
                            saw_edit = True
                        if any(k in low_name for k in ("bash", "shell", "command", "terminal")) and re.search(r"\b(pytest|test|unittest|npm test|pnpm test|go test|cargo test|py_compile)\b", inp_text, re.I):
                            saw_test = True
                            test_evidence.append({
                                "tool": name, "status": state.get("status") if isinstance(state, dict) else None,
                                "input": inp_text[:500],
                                "output": json.dumps(state.get("content"), ensure_ascii=False)[:1200] if isinstance(state, dict) else "",
                            })
                        tools.append({
                            "name": name,
                            "status": state.get("status") if isinstance(state, dict) else None,
                            "input": inp_text[:600],
                        })
        return {
            "texts": texts, "last_text": texts[-1] if texts else "", "tools": tools[-80:],
            "test_evidence": test_evidence[-12:], "done": done, "outcome": outcome,
            "saw_edit": saw_edit, "saw_test": saw_test,
        }

    async def _step(self, task_id: str) -> None:
        t = self._row(task_id)
        if not t or t["status"] not in ACTIVE_STATUSES:
            return
        if t["status"] == "queued" or not t.get("prompt_sent"):
            # If a previous response was lost after OpenCode accepted the
            # prompt, adopt the existing session instead of dispatching a
            # duplicate prompt. This is the ambiguity-safe path.
            existing_sid = str(t.get("session_id") or "")
            if existing_sid:
                try:
                    st, body = await self._http_json("GET", f"/api/session/{existing_sid}/message", timeout=30)
                    if st == 200 and isinstance(body.get("data"), list) and body["data"]:
                        self._update(task_id, prompt_sent=1, status="planning", error=None)
                        t = self._row(task_id) or t
                    else:
                        existing_sid = ""
                except Exception:
                    existing_sid = ""
            if not existing_sid and (t["status"] == "queued" or not t.get("prompt_sent")):
                res = await self._dispatch_prompt(t)
                if not res.get("ok"):
                    if res.get("cancelled"):
                        return
                    if res.get("transient"):
                        self._update(task_id, status="paused_waiting_gpu", error=res.get("error"))
                        self._event(task_id, "paused_waiting_gpu", {"error": res.get("error")})
                    else:
                        self._update(task_id, status="failed", error=res.get("error"), completed_at=_now())
                        self._event(task_id, "failed", {"error": res.get("error")})
                    return
                return
            if not t.get("prompt_sent"):
                return
        sid = str(t.get("session_id") or "")
        if not sid:
            self._update(task_id, status="queued", prompt_sent=0)
            return
        try:
            status, body = await self._http_json("GET", f"/api/session/{sid}/message", timeout=30)
        except Exception as exc:
            self._update(task_id, error=f"message_poll_{type(exc).__name__}")
            return
        if status != 200:
            if status in {404, 410}:
                self._update(task_id, status="failed", error=f"session_lost_http_{status}", completed_at=_now())
                self._event(task_id, "failed", {"error": f"session_lost_http_{status}"})
            else:
                self._update(task_id, error=f"message_poll_http_{status}")
            return
        messages = body.get("data") or []
        parsed = self._parse_messages(messages if isinstance(messages, list) else [])
        count = len(messages) if isinstance(messages, list) else 0
        new_status = t["status"]
        if parsed["saw_test"]:
            new_status = "testing"
        elif parsed["saw_edit"]:
            new_status = "editing"
        elif parsed["tools"] and new_status == "planning":
            new_status = "planning"
        if parsed["test_evidence"]:
            last = parsed["test_evidence"][-1]
            if last.get("status") in {"error", "failed"} or "failed" in (last.get("output") or "").lower():
                new_status = "fixing"
        if parsed["done"]:
            outcome = str(parsed.get("outcome") or "")
            failed_outcome = any(k in outcome.lower() for k in ("error", "fail", "abort", "cancel"))
            new_status = "failed" if failed_outcome else "review"
        # If the user cancelled while we were polling, do not resurrect it.
        fresh = self._row(task_id)
        if not fresh or fresh["status"] == "cancelled":
            return
        git = self._git_evidence(t["worktree"])
        checkpoint = {
            "message_count": count, "last_text": parsed["last_text"][-4000:],
            "tool_count": len(parsed["tools"]), "at": _now(),
            "session_id": sid,
        }
        updates: dict[str, Any] = {
            "status": new_status, "message_count": count,
            "last_text": parsed["last_text"][-12000:] if parsed["last_text"] else t.get("last_text"),
            "tools": parsed["tools"], "test_evidence": parsed["test_evidence"],
            "diff_stat": git["diff_stat"], "diff_check": git["diff_check"],
            "changed_files": git["changed_files"], "diff_patch": git["diff_patch"],
            "checkpoint": checkpoint,
        }
        if parsed["done"]:
            updates["outcome"] = parsed["outcome"]
            updates["completed_at"] = _now()
            updates["error"] = None if new_status == "review" else f"agent_outcome:{parsed['outcome']}"
        self._update(task_id, **updates)
        if parsed["done"]:
            self._record_project_memory(
                t, status=new_status, outcome=parsed["outcome"], git=git,
                last_text=parsed["last_text"], test_evidence=parsed["test_evidence"],
            )
            self._event(task_id, "review_ready" if new_status == "review" else "failed", {
                "outcome": parsed["outcome"], "diff_stat": git["diff_stat"], "changed_files": git["changed_files"],
            })
        elif count != int(t.get("message_count") or 0):
            self._event(task_id, "progress", {"message_count": count, "status": new_status, "tool_count": len(parsed["tools"])})

    async def _loop(self) -> None:
        while not self._stopping:
            try:
                with self._db_lock:
                    rows = self._db.execute(
                        "SELECT * FROM tasks WHERE status IN (%s) ORDER BY created_at ASC LIMIT ?" % ",".join("?" for _ in ACTIVE_STATUSES),
                        (*ACTIVE_STATUSES, self.max_concurrent * 2),
                    ).fetchall()
                now = time.time()
                for row in rows:
                    if self._stopping:
                        break
                    t = self._decode(row)
                    # Paused tasks wait for Qwen/vLLM to come back.  The
                    # router self-heal brings Qwen up; here we retry the
                    # dispatch with a bounded backoff.
                    if t["status"] == "paused_waiting_gpu":
                        cp = t.get("checkpoint") or {}
                        last_try = float(cp.get("last_dispatch_try") or 0)
                        if now - last_try < 20:
                            continue
                        cp["last_dispatch_try"] = now
                        self._update(t["id"], checkpoint=cp)
                    if t["id"] in self._active:
                        continue
                    started = t.get("started_at")
                    if started and now - float(_iso_to_ts(started)) > self.task_timeout_sec:
                        self._update(t["id"], status="failed", error="task_timeout", completed_at=_now())
                        self._event(t["id"], "failed", {"error": "task_timeout"})
                        continue
                    self._active.add(t["id"])
                    try:
                        await self._step(t["id"])
                    finally:
                        self._active.discard(t["id"])
                    await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                if self.log:
                    try:
                        self.log.warning("dev_agent_worker_error error=%s", self._last_error)
                    except Exception:
                        pass
            await asyncio.sleep(self.poll_sec)

    async def start(self) -> None:
        if self._worker is None or self._worker.done():
            self._stopping = False
            self._worker = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stopping = True
        if self._worker:
            self._worker.cancel()
            try:
                await self._worker
            except (asyncio.CancelledError, Exception):
                pass
        try:
            self._db.close()
        except Exception:
            pass


def _iso_to_ts(value: str) -> float:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except Exception:
        return time.time()
