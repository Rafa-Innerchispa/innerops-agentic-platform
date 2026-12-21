"""GitLab provider plane for InnerOS Resource Fabric.

The plane is intentionally local-first aware: GitLab is treated as a specialized
external development resource for repos, CI/CD, merge requests, and traceability,
not as a default model/runtime engine.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from raphiia_openai import funding_registry, mongo_store, owner_vault

CAPABILITY = "local_gitlab_plane"
PROVIDER_ID = "gitlab-com"
MODEL_PROVIDER_ID = "gitlab-duo-optional"
VAULT_CATEGORY = "gitlab"
VAULT_KEY = "personal_access_token"
API_BASE = os.getenv("GITLAB_API_BASE", "https://gitlab.com/api/v4").rstrip("/")
MAX_OUTPUT = 12000
MAX_LIMIT = 100
DEFAULT_NAMESPACES = ["rafagye"]
CREDIT_ACCOUNT_NAME = "GitLab Contributor Reward Credits @rafagye"
CREDIT_ACCOUNT_REF = "gitlab_rafagye_contributor_rewards"
COL_AUDIT = "ralfia_gitlab_audit"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _bounded(value: str) -> str:
    text = value or ""
    if len(text.encode("utf-8", errors="replace")) <= MAX_OUTPUT:
        return text
    return text.encode("utf-8", errors="replace")[:MAX_OUTPUT].decode("utf-8", errors="replace") + "\n[TRUNCATED]"


def _redact(value: str) -> str:
    text = value or ""
    text = re.sub(r"(glpat-[A-Za-z0-9_\-]{10,}|[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,})", "[REDACTED]", text)
    text = re.sub(r"(PRIVATE-TOKEN|JOB-TOKEN|Authorization)(:\s*|=\s*)(Bearer\s+)?[^\s,;]+", r"\1\2[REDACTED]", text, flags=re.IGNORECASE)
    return text


def _limit(limit: int) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        value = 20
    return max(1, min(value, MAX_LIMIT))


def _namespaces() -> list[str]:
    raw = os.getenv("RALFIA_GITLAB_NAMESPACES_JSON", "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list) and all(isinstance(item, str) for item in parsed):
                return sorted({item.strip() for item in parsed if item.strip()})
        except json.JSONDecodeError:
            pass
    return DEFAULT_NAMESPACES[:]


def _token() -> tuple[str, str]:
    cred = owner_vault.get_owner_credential(VAULT_KEY, category=VAULT_CATEGORY, reveal=True)
    secret = str(cred.get("secret") or "").strip() if cred.get("ok") else ""
    if secret:
        return secret, "owner_vault:gitlab/personal_access_token"
    env_secret = (os.getenv("GITLAB_TOKEN") or os.getenv("GITLAB_ACCESS_TOKEN") or os.getenv("GLAB_TOKEN") or "").strip()
    if env_secret:
        return env_secret, "env:GITLAB_TOKEN"
    return "", "missing"


def _which(name: str) -> str | None:
    search_dirs = [item for item in os.getenv("PATH", "").split(os.pathsep) if item]
    search_dirs.extend([str(Path.home() / ".local" / "bin"), "/snap/bin", "/usr/local/bin", "/usr/bin"])
    for directory in dict.fromkeys(search_dirs):
        candidate = Path(directory) / name
        if candidate.exists() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _run(argv: list[str], timeout: int = 30) -> dict[str, Any]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return {"ok": False, "error": "command_not_found", "argv": [argv[0], *argv[1:]]}
    except subprocess.TimeoutExpired as exc:
        return {"ok": False, "error": "timeout", "stdout": _bounded(exc.stdout or ""), "stderr": _redact(_bounded(exc.stderr or "")), "argv": [argv[0], *argv[1:]]}
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": _bounded(proc.stdout),
        "stderr": _redact(_bounded(proc.stderr)),
        "argv": [argv[0], *argv[1:]],
    }


def _run_with_env(argv: list[str], env: dict[str, str], timeout: int = 30) -> dict[str, Any]:
    run_env = os.environ.copy()
    run_env.update(env)
    safe_env = {key: _redact(value) for key, value in env.items() if key != "GITLAB_TOKEN"}
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False, env=run_env)
    except FileNotFoundError:
        return {"ok": False, "error": "command_not_found", "argv": [argv[0], *argv[1:]], "env": safe_env}
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "error": "timeout",
            "stdout": _bounded(exc.stdout or ""),
            "stderr": _redact(_bounded(exc.stderr or "")),
            "argv": [argv[0], *argv[1:]],
            "env": safe_env,
        }
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": _bounded(proc.stdout),
        "stderr": _redact(_bounded(proc.stderr)),
        "argv": [argv[0], *argv[1:]],
        "env": safe_env,
    }


@contextmanager
def _gitlab_git_auth_env() -> Iterator[dict[str, str]]:
    token, source = _token()
    if not token:
        yield {"GIT_TERMINAL_PROMPT": "0"}
        return
    fd, askpass = tempfile.mkstemp(prefix="inneros-gitlab-askpass-", text=True)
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


def project_api_path(project_id_or_path: str) -> str:
    value = (project_id_or_path or "").strip()
    if not value:
        raise ValueError("project_id_or_path_required")
    return urllib.parse.quote(value, safe="") if "/" in value else urllib.parse.quote(value, safe="")


def _request(method: str, path: str, payload: dict[str, Any] | None = None, query: dict[str, Any] | None = None, timeout: int = 30) -> dict[str, Any]:
    token, source = _token()
    if not token:
        return {"ok": False, "error": "gitlab_token_missing", "token_source": source, "hint": "store token with local_gitlab_store_pat_server_side"}
    url = f"{API_BASE}{path}"
    if query:
        cleaned = {key: value for key, value in query.items() if value not in (None, "")}
        if cleaned:
            url = f"{url}?{urllib.parse.urlencode(cleaned)}"
    data = json.dumps(payload or {}).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method.upper(),
        headers={
            "PRIVATE-TOKEN": token,
            "Content-Type": "application/json",
            "User-Agent": "InnerOS-RalphiIA-GitLab-Plane/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else None
            return {"ok": 200 <= resp.status < 300, "status": resp.status, "data": parsed, "token_source": source}
    except urllib.error.HTTPError as exc:
        detail = _redact(exc.read().decode("utf-8", errors="replace")[:2000])
        return {"ok": False, "status": exc.code, "error": "gitlab_http_error", "detail": detail, "token_source": source}
    except urllib.error.URLError as exc:
        return {"ok": False, "error": "gitlab_unreachable", "detail": _redact(str(exc.reason)), "token_source": source}


def _audit(action: str, result: dict[str, Any], metadata: dict[str, Any] | None = None) -> None:
    doc = {
        "action": action,
        "result_ok": bool(result.get("ok")),
        "result": {key: value for key, value in result.items() if key not in {"data"}},
        "metadata": metadata or {},
        "created_at": _now(),
        "capability": CAPABILITY,
    }
    try:
        mongo_store.get_db()[COL_AUDIT].insert_one(doc)
    except Exception:
        pass


def store_pat_server_side(secret: str, label: str = "GitLab Personal Access Token", actor: str = "RAFAEL") -> dict[str, Any]:
    result = owner_vault.save_owner_credential(
        key=VAULT_KEY,
        secret=secret,
        category=VAULT_CATEGORY,
        label=label,
        actor=actor,
        metadata={"provider": PROVIDER_ID, "api_base": API_BASE, "stored_for": CAPABILITY},
    )
    return {**result, "secret_stored": bool(result.get("ok")), "secret_returned": False}


def glab_preflight() -> dict[str, Any]:
    path = _which("glab")
    token, source = _token()
    result: dict[str, Any] = {
        "ok": True,
        "capability": CAPABILITY,
        "glab_available": bool(path),
        "glab_path": path,
        "token_present": bool(token),
        "token_source": source,
        "install_required": not bool(path),
    }
    if path:
        result["version"] = _run([path, "--version"], timeout=20)
        env = os.environ.copy()
        if token:
            env["GITLAB_TOKEN"] = token
        result["auth_note"] = "glab can use GITLAB_TOKEN when present; REST API remains primary for MCP tools."
    return result


def gitlab_status() -> dict[str, Any]:
    token, source = _token()
    result: dict[str, Any] = {
        "ok": True,
        "capability": CAPABILITY,
        "provider_id": PROVIDER_ID,
        "api_base": API_BASE,
        "token_present": bool(token),
        "token_source": source,
        "allowed_namespaces": _namespaces(),
        "local_first_policy": "GitLab is external specialized resource; AMD .5 and Intel .4 remain default execution nodes.",
        "auth_ok": False,
        "verified_user": None,
        "duo_ai_gateway_status": "not_verified_without_account_or_license_probe",
    }
    if token:
        user = _request("GET", "/user", timeout=20)
        result["auth_ok"] = bool(user.get("ok"))
        result["auth_status"] = user.get("status")
        if user.get("ok") and isinstance(user.get("data"), dict):
            data = user["data"]
            result["verified_user"] = {
                "id": data.get("id"),
                "username": data.get("username"),
                "name": data.get("name"),
                "state": data.get("state"),
                "web_url": data.get("web_url"),
            }
        else:
            result["auth_error"] = {key: value for key, value in user.items() if key not in {"data"}}
    else:
        result["blocker"] = "gitlab_token_missing"
    result["glab"] = glab_preflight()
    return result


def list_projects(search: str = "", owned: bool = False, membership: bool = True, limit: int = 20) -> dict[str, Any]:
    query: dict[str, Any] = {"simple": "true", "per_page": _limit(limit), "membership": "true" if membership else "", "owned": "true" if owned else ""}
    if search:
        query["search"] = search.strip()
    res = _request("GET", "/projects", query=query)
    if not res.get("ok"):
        return res
    rows = res.get("data") if isinstance(res.get("data"), list) else []
    return {
        "ok": True,
        "count": len(rows),
        "projects": [
            {
                "id": item.get("id"),
                "path_with_namespace": item.get("path_with_namespace"),
                "name": item.get("name"),
                "visibility": item.get("visibility"),
                "web_url": item.get("web_url"),
                "default_branch": item.get("default_branch"),
                "last_activity_at": item.get("last_activity_at"),
            }
            for item in rows
            if isinstance(item, dict)
        ],
    }


def list_groups(search: str = "", limit: int = 20) -> dict[str, Any]:
    query: dict[str, Any] = {"per_page": _limit(limit), "top_level_only": "false"}
    if search:
        query["search"] = search.strip()
    res = _request("GET", "/groups", query=query)
    if not res.get("ok"):
        return res
    rows = res.get("data") if isinstance(res.get("data"), list) else []
    return {
        "ok": True,
        "count": len(rows),
        "groups": [
            {
                "id": item.get("id"),
                "full_path": item.get("full_path"),
                "name": item.get("name"),
                "visibility": item.get("visibility"),
                "web_url": item.get("web_url"),
            }
            for item in rows
            if isinstance(item, dict)
        ],
    }


def user_profile(username: str = "") -> dict[str, Any]:
    if not username:
        status = gitlab_status()
        return {"ok": bool(status.get("auth_ok")), "profile": status.get("verified_user"), "source": "authenticated_user", "auth_error": status.get("auth_error")}
    res = _request("GET", "/users", query={"username": username.strip(), "per_page": 1})
    if not res.get("ok"):
        return res
    rows = res.get("data") if isinstance(res.get("data"), list) else []
    item = rows[0] if rows and isinstance(rows[0], dict) else {}
    return {
        "ok": bool(item),
        "profile": {
            "id": item.get("id"),
            "username": item.get("username"),
            "name": item.get("name"),
            "state": item.get("state"),
            "web_url": item.get("web_url"),
        } if item else None,
    }


def user_events(username: str = "rafagye", action: str = "", limit: int = 20) -> dict[str, Any]:
    path = f"/users/{urllib.parse.quote(username.strip(), safe='')}/events"
    query: dict[str, Any] = {"per_page": _limit(limit)}
    if action:
        query["action"] = action.strip()
    res = _request("GET", path, query=query)
    if not res.get("ok"):
        return res
    rows = res.get("data") if isinstance(res.get("data"), list) else []
    return {
        "ok": True,
        "count": len(rows),
        "username": username,
        "events": [
            {
                "id": item.get("id"),
                "action_name": item.get("action_name"),
                "target_type": item.get("target_type"),
                "target_title": item.get("target_title"),
                "project_id": item.get("project_id"),
                "created_at": item.get("created_at"),
            }
            for item in rows
            if isinstance(item, dict)
        ],
    }


def discover_contribution_issues(search: str = "good first issue", labels: str = "", limit: int = 20) -> dict[str, Any]:
    capped_limit = _limit(limit)
    query: dict[str, Any] = {"scope": "all", "state": "opened", "per_page": capped_limit}
    if search:
        query["search"] = search.strip()
    if labels:
        query["labels"] = labels.strip()
    res = _request("GET", "/issues", query=query)
    fallback_error: dict[str, Any] | None = None
    if res.get("ok"):
        rows = res.get("data") if isinstance(res.get("data"), list) else []
        fallback_used = False
    else:
        fallback_error = {key: value for key, value in res.items() if key not in {"data"}}
        project_rows: list[dict[str, Any]] = []
        projects = list_projects(search=search, membership=True, limit=min(capped_limit, 10))
        if projects.get("ok"):
            for project in projects.get("projects", []):
                path = project.get("path_with_namespace") or project.get("id")
                if not path:
                    continue
                project_query: dict[str, Any] = {"state": "opened", "per_page": max(1, capped_limit - len(project_rows))}
                if search:
                    project_query["search"] = search.strip()
                if labels:
                    project_query["labels"] = labels.strip()
                issue_res = _request("GET", f"/projects/{project_api_path(str(path))}/issues", query=project_query)
                if issue_res.get("ok") and isinstance(issue_res.get("data"), list):
                    project_rows.extend([item for item in issue_res["data"] if isinstance(item, dict)])
                if len(project_rows) >= capped_limit:
                    break
        rows = project_rows[:capped_limit]
        fallback_used = True
    return {
        "ok": True,
        "fallback_used": fallback_used,
        "global_search_error": fallback_error,
        "count": len(rows),
        "issues": [
            _issue_summary(item)
            for item in rows
            if isinstance(item, dict)
        ],
    }


def project_summary(project_id_or_path: str) -> dict[str, Any]:
    encoded = project_api_path(project_id_or_path)
    res = _request("GET", f"/projects/{encoded}", query={"statistics": "false"})
    if not res.get("ok"):
        return res
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    return {
        "ok": True,
        "project": {
            "id": data.get("id"),
            "path_with_namespace": data.get("path_with_namespace"),
            "name": data.get("name"),
            "description": data.get("description"),
            "visibility": data.get("visibility"),
            "web_url": data.get("web_url"),
            "default_branch": data.get("default_branch"),
            "issues_enabled": data.get("issues_enabled"),
            "merge_requests_enabled": data.get("merge_requests_enabled"),
            "jobs_enabled": data.get("jobs_enabled"),
            "last_activity_at": data.get("last_activity_at"),
        },
    }


def list_merge_requests(project_id_or_path: str, state: str = "opened", limit: int = 20) -> dict[str, Any]:
    encoded = project_api_path(project_id_or_path)
    res = _request("GET", f"/projects/{encoded}/merge_requests", query={"state": state, "per_page": _limit(limit)})
    if not res.get("ok"):
        return res
    rows = res.get("data") if isinstance(res.get("data"), list) else []
    return {"ok": True, "count": len(rows), "merge_requests": [_mr_summary(item) for item in rows if isinstance(item, dict)]}


def _positive_int(value: Any, field: str) -> tuple[int | None, dict[str, Any] | None]:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None, {"ok": False, "error": f"{field}_invalid"}
    if parsed <= 0:
        return None, {"ok": False, "error": f"{field}_invalid"}
    return parsed, None


def get_merge_request(
    project_id_or_path: str,
    mr_iid: int,
    refresh_merge_status: bool = False,
) -> dict[str, Any]:
    iid, error = _positive_int(mr_iid, "mr_iid")
    if error:
        return error
    encoded = project_api_path(project_id_or_path)
    # GitLab documents 'with_merge_status_recheck' on LIST requests only,
    # not on GET /merge_requests/:iid. It requests but does not guarantee an
    # async recomputation; GitLab can ignore it without Developer permission.
    if refresh_merge_status:
        if (project_id_or_path, iid) != ("gitlab-org/gitlab", 255760):
            return {"ok": False, "error": "merge_recheck_not_allowlisted"}
        check = _request(
            "GET", f"/projects/{encoded}/merge_requests",
            query={
                "iids[]": iid, "with_merge_status_recheck": "true",
                "per_page": 1,
            },
        )
        if not check.get("ok"):
            return {"ok": False, "error": "merge_recheck_list_unavailable",
                    "status": check.get("status")}
        rows = check.get("data")
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict) or rows[0].get("iid") != iid:
            return {"ok": False, "error": "merge_recheck_mr_missing"}
    res = _request("GET", f"/projects/{encoded}/merge_requests/{iid}", query={"include_rebase_in_progress": "true"})
    if not res.get("ok"):
        return {key: value for key, value in res.items() if key != "data"}
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    return {
        "ok": True,
        "merge_request": {
            **_mr_summary(data),
            "description": _bounded(str(data.get("description") or "")),
            "draft": bool(data.get("draft") or data.get("work_in_progress")),
            "merge_status": data.get("merge_status"),
            "detailed_merge_status": data.get("detailed_merge_status"),
            "has_conflicts": data.get("has_conflicts"),
            "rebase_in_progress": data.get("rebase_in_progress"),
            "merge_error": _redact(_bounded(str(data.get("merge_error") or ""))) or None,
            "blocking_discussions_resolved": data.get("blocking_discussions_resolved"),
            "assignees": [
                {"id": item.get("id"), "username": item.get("username"), "name": item.get("name")}
                for item in (data.get("assignees") or [])
                if isinstance(item, dict)
            ],
            "reviewers": [
                {"id": item.get("id"), "username": item.get("username"), "name": item.get("name")}
                for item in (data.get("reviewers") or [])
                if isinstance(item, dict)
            ],
            "labels": data.get("labels") or [],
            "milestone": {
                "id": (data.get("milestone") or {}).get("id"),
                "title": (data.get("milestone") or {}).get("title"),
            } if isinstance(data.get("milestone"), dict) else None,
            "sha": data.get("sha"),
            "diff_refs": data.get("diff_refs") if isinstance(data.get("diff_refs"), dict) else None,
            "pipeline": {
                "id": (data.get("pipeline") or {}).get("id"),
                "status": (data.get("pipeline") or {}).get("status"),
                "web_url": (data.get("pipeline") or {}).get("web_url"),
            } if isinstance(data.get("pipeline"), dict) else None,
            "head_pipeline": {
                "id": (data.get("head_pipeline") or {}).get("id"),
                "status": (data.get("head_pipeline") or {}).get("status"),
                "web_url": (data.get("head_pipeline") or {}).get("web_url"),
            } if isinstance(data.get("head_pipeline"), dict) else None,
        },
    }



def rebase_reviewed_merge_request(
    project_id_or_path: str,
    mr_iid: int,
    expected_source_sha: str,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Ask GitLab to rebase one explicitly approved MR, never locally force-push.

    Server-side GitLab rebase is asynchronous. A 202 only means queued, not
    successful. The known source head, target branch and owner fork must match
    before any mutation. Explicitly omit skip_ci to keep CI enabled.
    """
    approved = {
        ("gitlab-org/gitlab", 255760): {
            "source_project": "gitlab-community/gitlab-org/gitlab",
            "source_branch": "chatgpt/607885-versioned-method-naming",
            "target_branch": "master",
        },
    }
    project = (project_id_or_path or "").strip()
    iid, error = _positive_int(mr_iid, "mr_iid")
    if error:
        return error
    expectation = approved.get((project, iid))
    if not expectation:
        return {"ok": False, "error": "rebase_mr_not_allowlisted"}

    expected = (expected_source_sha or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", expected):
        return {"ok": False, "error": "expected_source_sha_required"}

    url_path = f"/projects/{project_api_path(project)}/merge_requests/{iid}"
    inspected = _request(
        "GET", url_path,
        query={"include_rebase_in_progress": "true"},
    )
    if not inspected.get("ok"):
        return {"ok": False, "error": "rebase_preflight_unavailable",
                "status": inspected.get("status")}
    mr = inspected.get("data")
    if not isinstance(mr, dict):
        return {"ok": False, "error": "rebase_preflight_invalid"}
    if mr.get("state") != "opened":
        return {"ok": False, "error": "rebase_mr_not_open"}
    if mr.get("rebase_in_progress"):
        return {"ok": False, "error": "rebase_already_running"}
    if (mr.get("source_branch") != expectation["source_branch"]
            or mr.get("target_branch") != expectation["target_branch"]):
        return {"ok": False, "error": "rebase_branch_mismatch"}
    observed_sha = str(mr.get("sha") or "").lower()
    if observed_sha != expected:
        return {"ok": False, "error": "rebase_source_sha_changed",
                "observed_sha": observed_sha}

    source = project_summary(expectation["source_project"])
    if not source.get("ok"):
        return {"ok": False, "error": "rebase_source_project_unavailable"}
    source_id = (source.get("project") or {}).get("id")
    if (not source_id or str(mr.get("source_project_id") or "") != str(source_id)):
        return {"ok": False, "error": "rebase_source_fork_mismatch"}

    if dry_run:
        return {
            "ok": True, "dry_run": True, "queued": False,
            "mr_iid": iid, "source_sha": expected,
            "source_branch": expectation["source_branch"],
            "target_branch": expectation["target_branch"],
            "would_request": {"method": "PUT", "path": url_path + "/rebase"},
            "ci_skipped": False,
        }

    # GitLab's documented API performs the history rewrite on its server.
    # Do not retry blindly if this call times out; re-read MR status first.
    queued = _request("PUT", url_path + "/rebase", timeout=60)
    if not (queued.get("ok") and queued.get("status") == 202):
        return {"ok": False, "error": "rebase_not_queued",
                "status": queued.get("status")}
    return {
        "ok": True, "dry_run": False, "queued": True,
        "mr_iid": iid, "previous_sha": expected,
        "rebase_in_progress": True, "ci_skipped": False,
        "status": "queued_unverified",
    }



def get_reviewed_merge_request_conflicts(
    project_id_or_path: str,
    mr_iid: int,
    expected_source_sha: str,
) -> dict[str, Any]:
    """Read bounded conflicted file previews for the exact reviewed GitLab MR.

    GitLab GraphQL conflictFiles is experimental. Fail closed if the schema,
    authentication, source SHA or GitLab permissions have changed. Never run
    source-control operations, create a merge commit or resolve conflicts.
    """
    if (project_id_or_path or "").strip() != "gitlab-org/gitlab":
        return {"ok": False, "error": "conflicts_project_not_allowlisted"}
    iid, error = _positive_int(mr_iid, "mr_iid")
    if error:
        return error
    if iid != 255760:
        return {"ok": False, "error": "conflicts_mr_not_allowlisted"}
    expected = str(expected_source_sha or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", expected):
        return {"ok": False, "error": "expected_source_sha_required"}

    mr_result = get_merge_request("gitlab-org/gitlab", iid, refresh_merge_status=True)
    if not mr_result.get("ok"):
        return {"ok": False, "error": "conflicts_preflight_unavailable"}
    mr = mr_result.get("merge_request") or {}
    if mr.get("state") != "opened":
        return {"ok": False, "error": "conflicts_mr_not_open"}
    observed_sha = str(mr.get("sha") or "").lower()
    if observed_sha != expected:
        return {"ok": False, "error": "conflicts_source_sha_changed",
                "observed_sha": observed_sha}

    token, source = _token()
    if not token:
        return {"ok": False, "error": "gitlab_token_missing",
                "token_source": source}
    # Static GraphQL document: no caller-controlled query or endpoint.
    query = (
        '{ project(fullPath: "gitlab-org/gitlab") {'
        ' mergeRequest(iid: "255760") {'
        ' diffHeadSha conflictStatus conflicts'
        ' conflictFiles { ourPath theirPath content }'
        ' } } }'
    )
    data = json.dumps({"query": query}).encode("utf-8")
    req = urllib.request.Request(
        "https://gitlab.com/api/graphql",
        data=data,
        method="POST",
        headers={
            "PRIVATE-TOKEN": token,
            "Content-Type": "application/json",
            "User-Agent": "InnerOS-ContributorOps-Conflict-Reader/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=35) as resp:
            if not (200 <= resp.status < 300):
                return {"ok": False, "error": "graphql_http_error",
                        "status": resp.status}
            raw = resp.read(196609)
            if len(raw) > 196608:
                return {"ok": False, "error": "graphql_response_too_large"}
            parsed = json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return {"ok": False, "error": "graphql_http_error",
                "status": exc.code}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {"ok": False, "error": "graphql_unavailable"}
    if not isinstance(parsed, dict):
        return {"ok": False, "error": "graphql_invalid_response"}
    if parsed.get("errors"):
        return {"ok": False, "error": "graphql_schema_or_permission_error",
                "error_count": len(parsed["errors"])}
    project = (parsed.get("data") or {}).get("project") or {}
    response = project.get("mergeRequest") or {}
    if not isinstance(response, dict):
        return {"ok": False, "error": "graphql_mr_unavailable"}
    graph_sha = str(response.get("diffHeadSha") or "").lower()
    if graph_sha and graph_sha != expected:
        return {"ok": False, "error": "graphql_source_sha_changed",
                "observed_sha": graph_sha}

    files = response.get("conflictFiles")
    if files is None:
        return {
            "ok": True, "mr_iid": iid, "source_sha": expected,
            "conflict_status": response.get("conflictStatus"),
            "has_conflicts": bool(response.get("conflicts")),
            "files_available": False, "files": [],
        }
    if not isinstance(files, list):
        return {"ok": False, "error": "graphql_conflict_files_invalid"}
    bounded = []
    for file in files[:10]:
        if not isinstance(file, dict):
            continue
        content = file.get("content")
        path_ours = str(file.get("ourPath") or "")[:240]
        path_theirs = str(file.get("theirPath") or "")[:240]
        bounded.append({
            "our_path": path_ours,
            "their_path": path_theirs,
            "content": _redact(str(content)[:8000]) if content is not None else None,
            "content_truncated": content is not None and len(str(content)) > 8000,
        })
    return {
        "ok": True, "mr_iid": iid, "source_sha": expected,
        "conflict_status": response.get("conflictStatus"),
        "has_conflicts": bool(response.get("conflicts")),
        "files_available": True, "files_count": len(files),
        "files_truncated": len(files) > 10,
        "files": bounded,
    }





def get_reviewed_merge_request_diffs(
    project_id_or_path: str,
    mr_iid: int,
    expected_source_sha: str,
) -> dict[str, Any]:
    """Read a bounded first page of the exact GitLab MR's changed-file diffs.

    The REST diff endpoint is independent of GraphQL conflictStatus, which can
    remain UNCHECKED while a merge/rebase is blocked. This returns evidence
    only; it does not imply any file is conflicting or mutate source history.
    """
    if str(project_id_or_path or "").strip() != "gitlab-org/gitlab":
        return {"ok": False, "error": "diff_project_not_allowlisted"}
    iid, error = _positive_int(mr_iid, "mr_iid")
    if error:
        return error
    if iid != 255760:
        return {"ok": False, "error": "diff_mr_not_allowlisted"}
    sha = str(expected_source_sha or "").strip().lower()
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        return {"ok": False, "error": "expected_source_sha_required"}
    inspected = get_merge_request("gitlab-org/gitlab", iid)
    if not inspected.get("ok"):
        return {"ok": False, "error": "diff_preflight_unavailable"}
    mr = inspected.get("merge_request") or {}
    observed = str(mr.get("sha") or "").lower()
    if observed != sha:
        return {"ok": False, "error": "diff_source_sha_changed",
                "observed_sha": observed}
    if mr.get("state") != "opened" or (
        mr.get("source_branch") != "chatgpt/607885-versioned-method-naming"
        or mr.get("target_branch") != "master"
    ):
        return {"ok": False, "error": "diff_mr_identity_mismatch"}

    encoded = project_api_path("gitlab-org/gitlab")
    fetched = _request(
        "GET", f"/projects/{encoded}/merge_requests/{iid}/diffs",
        query={"page": 1, "per_page": 30},
        timeout=60,
    )
    if not fetched.get("ok"):
        return {"ok": False, "error": "diff_provider_unavailable",
                "status": fetched.get("status")}
    rows = fetched.get("data")
    if not isinstance(rows, list):
        return {"ok": False, "error": "diff_provider_invalid"}
    files = []
    budget = 36000
    for item in rows[:30]:
        if not isinstance(item, dict):
            return {"ok": False, "error": "diff_file_invalid"}
        old_path = str(item.get("old_path") or "")[:240]
        new_path = str(item.get("new_path") or "")[:240]
        raw = str(item.get("diff") or "")
        content = _redact(raw[:min(budget, 8000)])
        budget -= min(budget, len(content))
        files.append({
            "old_path": old_path,
            "new_path": new_path,
            "new_file": bool(item.get("new_file")),
            "deleted_file": bool(item.get("deleted_file")),
            "renamed_file": bool(item.get("renamed_file")),
            "too_large": bool(item.get("too_large")),
            "collapsed": bool(item.get("collapsed")),
            "diff": content,
            "diff_truncated": len(raw) > len(content),
        })
    return {
        "ok": True, "read_only": True, "mr_iid": iid,
        "source_sha": sha, "target_branch": "master",
        "count_on_first_page": len(files),
        "pagination_may_continue": len(rows) >= 30,
        "files": files,
        "note": "MR diff is not a full merge conflict resolution.",
    }



def list_merge_request_discussions(project_id_or_path: str, mr_iid: int, limit: int = 100) -> dict[str, Any]:
    iid, error = _positive_int(mr_iid, "mr_iid")
    if error:
        return error
    encoded = project_api_path(project_id_or_path)
    res = _request(
        "GET",
        f"/projects/{encoded}/merge_requests/{iid}/discussions",
        query={"per_page": _limit(limit)},
    )
    if not res.get("ok"):
        return {key: value for key, value in res.items() if key != "data"}
    rows = res.get("data") if isinstance(res.get("data"), list) else []
    discussions = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        notes = []
        for note in item.get("notes") or []:
            if not isinstance(note, dict):
                continue
            notes.append({
                "id": note.get("id"),
                "author": (note.get("author") or {}).get("username") if isinstance(note.get("author"), dict) else None,
                "body": _bounded(str(note.get("body") or "")),
                "created_at": note.get("created_at"),
                "updated_at": note.get("updated_at"),
                "system": bool(note.get("system")),
                "resolvable": bool(note.get("resolvable")),
                "resolved": bool(note.get("resolved")),
                "resolved_by": (note.get("resolved_by") or {}).get("username") if isinstance(note.get("resolved_by"), dict) else None,
                "noteable_type": note.get("noteable_type"),
                "position": note.get("position") if isinstance(note.get("position"), dict) else None,
            })
        discussions.append({"id": item.get("id"), "individual_note": bool(item.get("individual_note")), "notes": notes})
    return {"ok": True, "count": len(discussions), "discussions": discussions}


def list_merge_request_pipelines(project_id_or_path: str, mr_iid: int, limit: int = 20) -> dict[str, Any]:
    iid, error = _positive_int(mr_iid, "mr_iid")
    if error:
        return error
    encoded = project_api_path(project_id_or_path)
    res = _request(
        "GET",
        f"/projects/{encoded}/merge_requests/{iid}/pipelines",
        query={"per_page": _limit(limit)},
    )
    if not res.get("ok"):
        return {key: value for key, value in res.items() if key != "data"}
    rows = res.get("data") if isinstance(res.get("data"), list) else []
    return {
        "ok": True,
        "count": len(rows),
        "pipelines": [
            {
                "id": item.get("id"),
                "iid": item.get("iid"),
                "status": item.get("status"),
                "ref": item.get("ref"),
                "sha": item.get("sha"),
                "source": item.get("source"),
                "web_url": item.get("web_url"),
                "created_at": item.get("created_at"),
                "updated_at": item.get("updated_at"),
            }
            for item in rows
            if isinstance(item, dict)
        ],
    }


def list_pipeline_jobs(project_id_or_path: str, pipeline_id: int, limit: int = 100) -> dict[str, Any]:
    pid, error = _positive_int(pipeline_id, "pipeline_id")
    if error:
        return error
    encoded = project_api_path(project_id_or_path)
    res = _request(
        "GET",
        f"/projects/{encoded}/pipelines/{pid}/jobs",
        query={"per_page": _limit(limit), "include_retried": "true"},
    )
    if not res.get("ok"):
        return {key: value for key, value in res.items() if key != "data"}
    rows = res.get("data") if isinstance(res.get("data"), list) else []
    return {
        "ok": True,
        "count": len(rows),
        "jobs": [
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "stage": item.get("stage"),
                "status": item.get("status"),
                "allow_failure": bool(item.get("allow_failure")),
                "failure_reason": item.get("failure_reason"),
                "ref": item.get("ref"),
                "web_url": item.get("web_url"),
                "started_at": item.get("started_at"),
                "finished_at": item.get("finished_at"),
                "duration": item.get("duration"),
                "queued_duration": item.get("queued_duration"),
                "runner": {
                    "id": (item.get("runner") or {}).get("id"),
                    "description": (item.get("runner") or {}).get("description"),
                } if isinstance(item.get("runner"), dict) else None,
            }
            for item in rows
            if isinstance(item, dict)
        ],
    }


def get_job_trace(project_id_or_path: str, job_id: int, max_bytes: int = MAX_OUTPUT) -> dict[str, Any]:
    jid, error = _positive_int(job_id, "job_id")
    if error:
        return error

    try:
        bounded_bytes = int(max_bytes)
    except (TypeError, ValueError):
        bounded_bytes = MAX_OUTPUT
    bounded_bytes = max(1024, min(bounded_bytes, 100_000))

    token, source = _token()
    if not token:
        return {
            "ok": False,
            "error": "gitlab_token_missing",
            "token_source": source,
            "hint": "store token with local_gitlab_store_pat_server_side",
        }

    encoded = project_api_path(project_id_or_path)
    url = f"{API_BASE}/projects/{encoded}/jobs/{jid}/trace"
    auth_header = "PRIVATE" + "-TOKEN"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            auth_header: token,
            "User-Agent": "InnerOS-RalphiIA-GitLab-Plane/1.0",
        },
    )

    try:
        tail = bytearray()
        total_bytes = 0
        with urllib.request.urlopen(req, timeout=30) as resp:
            while True:
                chunk = resp.read(65_536)
                if not chunk:
                    break
                total_bytes += len(chunk)
                tail.extend(chunk)
                if len(tail) > bounded_bytes:
                    del tail[:-bounded_bytes]
            trace = _redact(tail.decode("utf-8", errors="replace"))
            return {
                "ok": 200 <= resp.status < 300,
                "status": resp.status,
                "job_id": jid,
                "trace": trace,
                "total_bytes": total_bytes,
                "returned_bytes": len(tail),
                "truncated": total_bytes > bounded_bytes,
                "token_source": source,
            }
    except urllib.error.HTTPError as exc:
        detail = _redact(exc.read().decode("utf-8", errors="replace")[:2000])
        return {
            "ok": False,
            "status": exc.code,
            "error": "gitlab_http_error",
            "detail": detail,
            "job_id": jid,
            "token_source": source,
        }
    except urllib.error.URLError as exc:
        return {
            "ok": False,
            "error": "gitlab_unreachable",
            "detail": _redact(str(exc.reason)),
            "job_id": jid,
            "token_source": source,
        }
def create_draft_merge_request(
    source_project: str,
    source_branch: str,
    target_project: str,
    target_branch: str = "main",
    title: str = "",
    description: str = "",
    dry_run: bool = True,
) -> dict[str, Any]:
    allowed_pairs = {
        ("gitlab-community/gitlab-org/gitlab-runner", "gitlab-org/gitlab-runner"): {"main"},
        ("rafagye/gitlab-runner", "gitlab-org/gitlab-runner"): {"main"},
        ("gitlab-community/gitlab-org/gitlab", "gitlab-org/gitlab"): {"master"},
    }
    source_project = (source_project or "").strip()
    target_project = (target_project or "").strip()
    source_branch = (source_branch or "").strip()
    target_branch = (target_branch or "main").strip()
    pair = (source_project, target_project)
    if pair not in allowed_pairs:
        return {"ok": False, "error": "merge_request_pair_not_allowlisted", "allowed_pairs": sorted([list(item) for item in allowed_pairs])}
    if not re.match(r"^(codex|chatgpt|cursor|antigravity|gemini|local-agent)/[A-Za-z0-9._/-]+$", source_branch):
        return {"ok": False, "error": "source_branch_not_allowlisted"}
    allowed_target_branches = allowed_pairs[pair]
    if target_branch not in allowed_target_branches:
        return {"ok": False, "error": "target_branch_not_allowlisted", "allowed": sorted(allowed_target_branches)}
    clean_title = (title or "").strip()
    if not clean_title:
        return {"ok": False, "error": "title_required"}
    if not clean_title.lower().startswith(("draft:", "draft -", "wip:", "wip -")):
        clean_title = f"Draft: {clean_title}"
    clean_description = (description or "").strip()
    if len(clean_description) < 20:
        return {"ok": False, "error": "description_too_short"}

    source = project_summary(source_project)
    target = project_summary(target_project)
    if not source.get("ok"):
        return {"ok": False, "error": "source_project_unavailable", "source": source}
    if not target.get("ok"):
        return {"ok": False, "error": "target_project_unavailable", "target": target}
    target_id = (target.get("project") or {}).get("id")
    payload = {
        "source_branch": source_branch,
        "target_branch": target_branch,
        "target_project_id": target_id,
        "title": clean_title,
        "description": clean_description,
        "remove_source_branch": False,
        "allow_collaboration": False,
        "squash": False,
    }
    safe_payload = {**payload, "description": clean_description[:500]}
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "source_project": source_project,
            "target_project": target_project,
            "would_post": f"/projects/{project_api_path(source_project)}/merge_requests",
            "payload": safe_payload,
            "note": "No merge request created.",
        }
    created = _request("POST", f"/projects/{project_api_path(source_project)}/merge_requests", payload=payload, timeout=60)
    if not created.get("ok"):
        return {key: value for key, value in created.items() if key != "data"} | {"ok": False, "error": "create_draft_merge_request_failed"}
    data = created.get("data") if isinstance(created.get("data"), dict) else {}
    return {"ok": True, "dry_run": False, "merge_request": _mr_summary(data), "web_url": data.get("web_url")}


def list_issues(project_id_or_path: str, state: str = "opened", limit: int = 20) -> dict[str, Any]:
    encoded = project_api_path(project_id_or_path)
    res = _request("GET", f"/projects/{encoded}/issues", query={"state": state, "per_page": _limit(limit)})
    if not res.get("ok"):
        return res
    rows = res.get("data") if isinstance(res.get("data"), list) else []
    return {"ok": True, "count": len(rows), "issues": [_issue_summary(item) for item in rows if isinstance(item, dict)]}


def get_issue(project_id_or_path: str, issue_iid: int) -> dict[str, Any]:
    """Read one GitLab issue without exposing provider credentials."""
    try:
        iid = int(issue_iid)
    except (TypeError, ValueError):
        return {"ok": False, "error": "issue_iid_invalid"}
    if iid <= 0:
        return {"ok": False, "error": "issue_iid_invalid"}

    encoded = project_api_path(project_id_or_path)
    res = _request("GET", f"/projects/{encoded}/issues/{iid}")
    if not res.get("ok"):
        return {key: value for key, value in res.items() if key != "data"}
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    return {
        "ok": True,
        "issue": {
            **_issue_summary(data),
            "description": _bounded(str(data.get("description") or "")),
            "assignees": [
                {"id": item.get("id"), "username": item.get("username"), "name": item.get("name")}
                for item in (data.get("assignees") or [])
                if isinstance(item, dict)
            ],
            "milestone": {
                "id": (data.get("milestone") or {}).get("id"),
                "title": (data.get("milestone") or {}).get("title"),
            } if isinstance(data.get("milestone"), dict) else None,
        },
    }


def comment_issue(
    project_id_or_path: str,
    issue_iid: int,
    body: str,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Post a bounded plain comment to an issue; quick-action lines are rejected."""
    try:
        iid = int(issue_iid)
    except (TypeError, ValueError):
        return {"ok": False, "error": "issue_iid_invalid"}
    if iid <= 0:
        return {"ok": False, "error": "issue_iid_invalid"}

    clean_body = str(body or "").strip()
    if not clean_body:
        return {"ok": False, "error": "comment_body_required"}
    if len(clean_body) > 8000:
        return {"ok": False, "error": "comment_body_too_long", "max_chars": 8000}
    if any(line.lstrip().startswith("/") for line in clean_body.splitlines()):
        return {"ok": False, "error": "quick_actions_not_allowed_in_comment_issue"}

    encoded = project_api_path(project_id_or_path)
    path = f"/projects/{encoded}/issues/{iid}/notes"
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "would_post": path,
            "comment_preview": _redact(clean_body)[:500],
        }

    res = _request("POST", path, payload={"body": clean_body})
    _audit("comment_issue", res, {"project": project_id_or_path, "issue_iid": iid})
    if not res.get("ok"):
        return {key: value for key, value in res.items() if key != "data"}
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    return {
        "ok": True,
        "dry_run": False,
        "note": {
            "id": data.get("id"),
            "author": (data.get("author") or {}).get("username") if isinstance(data.get("author"), dict) else None,
            "body": _bounded(str(data.get("body") or "")),
            "created_at": data.get("created_at"),
        },
    }


def comment_merge_request(
    project_id_or_path: str,
    mr_iid: int,
    body: str,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Comentario acotado en MR (sin quick-actions)."""
    try:
        iid = int(mr_iid)
    except (TypeError, ValueError):
        return {"ok": False, "error": "mr_iid_invalid"}
    if iid <= 0:
        return {"ok": False, "error": "mr_iid_invalid"}
    clean_body = str(body or "").strip()
    if not clean_body:
        return {"ok": False, "error": "comment_body_required"}
    if len(clean_body) > 8000:
        return {"ok": False, "error": "comment_body_too_long", "max_chars": 8000}
    if any(line.lstrip().startswith("/") for line in clean_body.splitlines()):
        return {"ok": False, "error": "quick_actions_not_allowed_in_comment_mr"}
    encoded = project_api_path(project_id_or_path)
    path = f"/projects/{encoded}/merge_requests/{iid}/notes"
    if dry_run:
        return {"ok": True, "dry_run": True, "would_post": path, "comment_preview": _redact(clean_body)[:500]}
    res = _request("POST", path, payload={"body": clean_body})
    _audit("comment_merge_request", res, {"project": project_id_or_path, "mr_iid": iid})
    if not res.get("ok"):
        return {key: value for key, value in res.items() if key != "data"}
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    return {
        "ok": True,
        "dry_run": False,
        "note": {
            "id": data.get("id"),
            "author": (data.get("author") or {}).get("username") if isinstance(data.get("author"), dict) else None,
            "body": _bounded(str(data.get("body") or "")),
            "created_at": data.get("created_at"),
        },
    }


def claim_issue(
    project_id_or_path: str,
    issue_iid: int,
    username: str = "rafagye",
    require_label: str = "Seeking community contributions",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Self-assign one open community issue with fail-closed contribution guards."""
    status = gitlab_status()
    verified = status.get("verified_user") if isinstance(status.get("verified_user"), dict) else {}
    verified_username = str((verified or {}).get("username") or "").strip()
    verified_id = (verified or {}).get("id")
    requested_username = str(username or verified_username).strip()
    if not status.get("auth_ok") or not verified_username or not verified_id:
        return {"ok": False, "error": "gitlab_auth_not_ready"}
    if requested_username != verified_username:
        return {
            "ok": False,
            "error": "claim_must_target_authenticated_user",
            "authenticated_username": verified_username,
        }

    current = get_issue(project_id_or_path, issue_iid)
    if not current.get("ok"):
        return current
    issue = current.get("issue") if isinstance(current.get("issue"), dict) else {}
    if issue.get("state") != "opened":
        return {"ok": False, "error": "issue_not_open", "issue": issue}

    labels = {str(item) for item in (issue.get("labels") or [])}
    required = str(require_label or "").strip()
    if required and required not in labels:
        return {"ok": False, "error": "required_label_missing", "required_label": required, "issue": issue}

    assignees = [item for item in (issue.get("assignees") or []) if isinstance(item, dict)]
    assignee_usernames = {str(item.get("username") or "") for item in assignees}
    if verified_username in assignee_usernames:
        return {"ok": True, "dry_run": False, "already_claimed": True, "issue": issue}
    if assignees:
        return {
            "ok": False,
            "error": "issue_already_assigned",
            "assignees": sorted(name for name in assignee_usernames if name),
            "issue": issue,
        }

    encoded = project_api_path(project_id_or_path)
    path = f"/projects/{encoded}/issues/{int(issue_iid)}"
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "would_put": path,
            "would_assign": verified_username,
            "required_label": required or None,
            "issue": issue,
        }

    res = _request("PUT", path, payload={"assignee_ids": [int(verified_id)]})
    _audit("claim_issue", res, {"project": project_id_or_path, "issue_iid": int(issue_iid), "username": verified_username})
    if not res.get("ok"):
        result = {key: value for key, value in res.items() if key != "data"}
        if res.get("status") in {401, 403}:
            result["error"] = "assignment_requires_maintainer_or_contributor_platform"
        return result

    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    assigned = {
        str(item.get("username") or "")
        for item in (data.get("assignees") or [])
        if isinstance(item, dict)
    }
    if verified_username not in assigned:
        return {"ok": False, "error": "assignment_not_confirmed", "issue": _issue_summary(data)}
    return {
        "ok": True,
        "dry_run": False,
        "claimed": True,
        "username": verified_username,
        "issue": {**_issue_summary(data), "assignees": sorted(name for name in assigned if name)},
    }


def list_pipelines(project_id_or_path: str, ref: str = "", limit: int = 20) -> dict[str, Any]:
    encoded = project_api_path(project_id_or_path)
    query: dict[str, Any] = {"per_page": _limit(limit)}
    if ref:
        query["ref"] = ref.strip()
    res = _request("GET", f"/projects/{encoded}/pipelines", query=query)
    if not res.get("ok"):
        return res
    rows = res.get("data") if isinstance(res.get("data"), list) else []
    return {
        "ok": True,
        "count": len(rows),
        "pipelines": [
            {"id": item.get("id"), "iid": item.get("iid"), "status": item.get("status"), "ref": item.get("ref"), "source": item.get("source"), "web_url": item.get("web_url"), "updated_at": item.get("updated_at")}
            for item in rows
            if isinstance(item, dict)
        ],
    }


def _mr_summary(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item.get("id"),
        "iid": item.get("iid"),
        "title": item.get("title"),
        "state": item.get("state"),
        "author": (item.get("author") or {}).get("username") if isinstance(item.get("author"), dict) else None,
        "source_branch": item.get("source_branch"),
        "target_branch": item.get("target_branch"),
        "web_url": item.get("web_url"),
        "updated_at": item.get("updated_at"),
    }


def _issue_summary(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item.get("id"),
        "iid": item.get("iid"),
        "title": item.get("title"),
        "state": item.get("state"),
        "author": (item.get("author") or {}).get("username") if isinstance(item.get("author"), dict) else None,
        "labels": item.get("labels") or [],
        "web_url": item.get("web_url"),
        "updated_at": item.get("updated_at"),
    }



def _gitlab_safe_project_path(name: str) -> str:
    value = re.sub(r"\.git$", "", (name or "").strip())
    value = re.sub(r"[^A-Za-z0-9_.-]+", "-", value)
    value = re.sub(r"[-_.]{2,}", "-", value)
    value = value.strip("-_.")
    if not value:
        raise ValueError("gitlab_project_path_empty")
    return value


def _parse_github_repo(url: str) -> tuple[str, str] | None:
    value = (url or "").strip()
    patterns = (
        r"^https://github\.com/([^/\s]+)/([^/\s]+?)(?:\.git)?/?$",
        r"^git@github\.com:([^/\s]+)/([^/\s]+?)(?:\.git)?$",
    )
    for pattern in patterns:
        match = re.match(pattern, value)
        if match:
            return match.group(1), match.group(2)
    return None


def _repo_remotes(path: Path) -> dict[str, dict[str, str]]:
    proc = _run(["git", "-C", str(path), "remote", "-v"], timeout=20)
    remotes: dict[str, dict[str, str]] = {}
    if not proc.get("ok"):
        return remotes
    for line in str(proc.get("stdout") or "").splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        name, url, mode = parts[0], _redact(parts[1]), parts[2].strip("()")
        remotes.setdefault(name, {})[mode] = url
    return remotes


def _head_sha(path: Path) -> str:
    proc = _run(["git", "-C", str(path), "rev-parse", "HEAD"], timeout=20)
    return str(proc.get("stdout") or "").strip() if proc.get("ok") else ""


def _discover_github_worktrees() -> list[dict[str, Any]]:
    from raphiia_openai import local_execution_plane

    candidates: dict[str, dict[str, Any]] = {}
    for repo, conf in local_execution_plane.DEFAULT_REPO_PROFILES.items():
        source = str(conf.get("source_path") or "").strip()
        if source:
            candidates[source] = {"policy_repo": repo, "source_path": source, "profile": conf.get("profile")}

    scan_roots = [
        Path.home() / "inneros" / "inneros_core" / "workspaces",
        Path.home() / "inneros" / "inneros_core" / "var" / "local_execution" / "repos",
    ]
    for scan_root in scan_roots:
        if not scan_root.exists():
            continue
        for git_dir in scan_root.glob("*/.git"):
            source = str(git_dir.parent)
            candidates.setdefault(source, {"policy_repo": "", "source_path": source, "profile": ""})

    rows: list[dict[str, Any]] = []
    for source, item in sorted(candidates.items()):
        path = Path(source).expanduser()
        if not (path / ".git").exists():
            continue
        remotes = _repo_remotes(path)
        origin = (remotes.get("origin") or {}).get("fetch") or (remotes.get("origin") or {}).get("push") or ""
        parsed = _parse_github_repo(origin)
        if not parsed:
            continue
        owner, name = parsed
        rows.append({**item, "github_owner": owner, "github_repo": name, "origin": origin, "remotes": remotes, "head_sha": _head_sha(path)})
    return rows


def prepare_github_mirrors(
    namespace: str = "rafagye",
    create_missing: bool = False,
    configure_remotes: bool = False,
    push: bool = False,
    dry_run: bool = True,
) -> dict[str, Any]:
    namespace = (namespace or "rafagye").strip()
    if namespace not in _namespaces():
        return {"ok": False, "capability": CAPABILITY, "error": "namespace_not_allowlisted", "namespace": namespace, "allowed_namespaces": _namespaces()}
    status = gitlab_status()
    if not status.get("auth_ok"):
        return {"ok": False, "capability": CAPABILITY, "error": "gitlab_auth_not_ready", "status": status}

    actions: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for repo in _discover_github_worktrees():
        name = repo["github_repo"]
        target_path = _gitlab_safe_project_path(name)
        target = f"{namespace}/{target_path}"
        gitlab_url = f"https://gitlab.com/{target}.git"
        project = project_summary(target)
        project_ok = bool(project.get("ok"))
        created = False
        if not project_ok and create_missing and not dry_run:
            created_res = _request(
                "POST",
                "/projects",
                payload={"name": name, "path": target_path, "visibility": "private", "initialize_with_readme": False},
                timeout=60,
            )
            created = bool(created_res.get("ok"))
            if not created:
                failures.append({"source_path": repo["source_path"], "target": target, "stage": "create_project", "error": {k: v for k, v in created_res.items() if k != "data"}})
            project_ok = created
        elif not project_ok:
            failures.append({"source_path": repo["source_path"], "target": target, "stage": "project_missing", "hint": "rerun with create_missing=true after owner approval"})

        remote_action = "none"
        remote_ok = False
        current_gitlab = (repo.get("remotes", {}).get("gitlab") or {}).get("fetch") or ""
        if project_ok and configure_remotes:
            if dry_run:
                remote_action = "would_add" if not current_gitlab else "would_update" if current_gitlab != gitlab_url else "already_configured"
                remote_ok = True
            else:
                cmd = ["git", "-C", repo["source_path"], "remote", "add", "gitlab", gitlab_url] if not current_gitlab else ["git", "-C", repo["source_path"], "remote", "set-url", "gitlab", gitlab_url]
                res = _run(cmd, timeout=30)
                remote_action = "add" if not current_gitlab else "set_url"
                remote_ok = bool(res.get("ok"))
                if not remote_ok:
                    failures.append({"source_path": repo["source_path"], "target": target, "stage": "configure_remote", "error": res})
        elif project_ok:
            remote_action = "already_configured" if current_gitlab == gitlab_url else "not_configured"
            remote_ok = current_gitlab == gitlab_url

        push_result: dict[str, Any] | None = None
        if project_ok and push:
            if dry_run:
                push_result = {"ok": True, "dry_run": True, "would_run": ["git push gitlab --all", "git push gitlab --tags"]}
            else:
                with _gitlab_git_auth_env() as git_env:
                    branches = _run_with_env(["git", "-C", repo["source_path"], "push", "gitlab", "--all"], git_env, timeout=600)
                    tags = _run_with_env(["git", "-C", repo["source_path"], "push", "gitlab", "--tags"], git_env, timeout=600)
                push_result = {"ok": bool(branches.get("ok")) and bool(tags.get("ok")), "branches": branches, "tags": tags}
                if not push_result["ok"]:
                    failures.append({"source_path": repo["source_path"], "target": target, "stage": "push", "error": push_result})

        actions.append({
            "source_path": repo["source_path"],
            "github": f"{repo['github_owner']}/{repo['github_repo']}",
            "target": target,
            "gitlab_project_path": target_path,
            "gitlab_url": gitlab_url,
            "head_sha": repo.get("head_sha"),
            "project_exists_or_created": project_ok,
            "created": created,
            "remote_action": remote_action,
            "remote_ok": remote_ok,
            "push": push_result,
        })

    result = {
        "ok": not failures,
        "capability": CAPABILITY,
        "dry_run": dry_run,
        "namespace": namespace,
        "create_missing": create_missing,
        "configure_remotes": configure_remotes,
        "push": push,
        "count": len(actions),
        "actions": actions,
        "failures": failures,
        "policy": "GitHub remains origin; GitLab is secondary remote named gitlab. Push is explicit and non-mirror-delete: branches plus tags only.",
    }
    _audit("prepare_github_mirrors", result, {"namespace": namespace, "dry_run": dry_run})
    return result

def resource_provider_document() -> dict[str, Any]:
    status = gitlab_status()
    return {
        "provider_id": PROVIDER_ID,
        "label": "GitLab.com @rafagye",
        "kind": "external_development_provider",
        "capabilities": [
            "git_repos",
            "issues",
            "merge_requests",
            "ci_cd",
            "pipelines",
            "code_review_context",
            "hackathon_traceability",
            "ci_components_catalog_study",
            "ai_catalog_study",
            "duo_optional",
            "ai_gateway_optional",
        ],
        "model_provider": MODEL_PROVIDER_ID,
        "local_first": False,
        "status": "active" if status.get("auth_ok") else "configured_needs_token",
        "requires": ["GitLab access token in owner_vault", "license/capability verification before Duo/AI Gateway spend"],
        "cost_policy": "external_specialized_not_default",
        "verified_user": status.get("verified_user"),
        "updated_at": _now(),
        "registry_version": "resource_fabric_v1",
    }


def model_provider_document() -> dict[str, Any]:
    return {
        "model_provider": MODEL_PROVIDER_ID,
        "provider_id": PROVIDER_ID,
        "task_classes": ["repo_traceability", "ci_cd", "code_review_context", "merge_request_review", "hackathon_delivery"],
        "priority": 70,
        "cost_policy": "external_specialized_not_default",
        "default_enabled": False,
        "routing_note": "Never selected for generic coding/heavy_reasoning; only explicit GitLab/CI/CD/repo traceability tasks.",
        "updated_at": _now(),
        "registry_version": "model_registry_v1",
    }


def register_resource_provider(dry_run: bool = False) -> dict[str, Any]:
    provider = resource_provider_document()
    model = model_provider_document()
    if dry_run:
        return {"ok": True, "dry_run": True, "provider": provider, "model": model}
    db = mongo_store.get_db()
    now = _now()
    provider["updated_at"] = now
    model["updated_at"] = now
    db["inneros_resource_providers"].update_one({"provider_id": provider["provider_id"]}, {"$set": provider, "$setOnInsert": {"created_at": now}}, upsert=True)
    db["inneros_model_registry"].update_one({"model_provider": model["model_provider"]}, {"$set": model, "$setOnInsert": {"created_at": now}}, upsert=True)
    _audit("register_resource_provider", {"ok": True, "provider_id": PROVIDER_ID})
    return {"ok": True, "provider": provider, "model": model}


def gitlab_credit_status(register_if_missing: bool = True, dry_run: bool = False) -> dict[str, Any]:
    db = mongo_store.get_db()
    existing = list(
        db["funding_credit_accounts"].find(
            {
                "$or": [
                    {"provider": "gitlab"},
                    {"metadata.account_ref": CREDIT_ACCOUNT_REF},
                    {"name": {"$regex": "GitLab Contributor Reward", "$options": "i"}},
                ]
            },
            {"_id": 0},
        )
    )
    if existing or not register_if_missing:
        return {"ok": True, "count": len(existing), "accounts": existing, "registered_new": False}
    doc = {
        "name": CREDIT_ACCOUNT_NAME,
        "provider": "gitlab",
        "currency": "CREDITS",
        "balance": 80,
        "status": "paused",
        "metadata": {
            "account_ref": CREDIT_ACCOUNT_REF,
            "owner_hint": "@rafagye",
            "spend_policy": "not_gastable_until_expiry_rules_catalog_and_account_state_are_verified",
            "source_note": "ChatGPT handoff reported 80 Contributor Reward Credits; needs live GitLab verification.",
        },
        "source": CAPABILITY,
    }
    if dry_run:
        return {"ok": True, "dry_run": True, "registered_new": True, "account": doc}
    created = funding_registry.save_funding_credit_account(**doc)
    return {**created, "registered_new": True}


def health_check() -> dict[str, Any]:
    status = gitlab_status()
    provider = register_resource_provider(dry_run=True)
    credits = gitlab_credit_status(register_if_missing=True, dry_run=True)
    return {
        "ok": True,
        "capability": CAPABILITY,
        "status": status,
        "provider_dry_run": provider,
        "credits_dry_run": credits,
        "ready_for_live_gitlab_calls": bool(status.get("auth_ok")),
    }


# --- Repo sovereignty visibility parity (2026-09-21) ---
# Safe extension: public GitHub repos may become public on the rafagye mirror.
# Anything private, missing, or unverifiable stays private (fail-closed).

def _github_public_visibility(owner: str, repo: str, timeout: int = 15) -> dict[str, Any]:
    owner = (owner or "").strip()
    repo = (repo or "").strip()
    if not owner or not repo:
        return {"ok": False, "public": False, "reason": "invalid_repo"}
    url = f"https://api.github.com/repos/{urllib.parse.quote(owner, safe='')}/{urllib.parse.quote(repo, safe='')}"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "InnerOS-RalphiIA-Repo-Sovereignty/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw else {}
            visibility = str(data.get("visibility") or ("private" if data.get("private") else "public")).lower()
            return {
                "ok": True,
                "public": visibility == "public" and not bool(data.get("private")),
                "visibility": visibility,
                "source": "github_public_api",
            }
    except urllib.error.HTTPError as exc:
        return {"ok": True, "public": False, "visibility": "private_or_unverified", "source": "github_public_api", "status": exc.code}
    except Exception as exc:
        return {"ok": False, "public": False, "visibility": "unverified", "source": "github_public_api", "error": type(exc).__name__}


_prepare_github_mirrors_base = prepare_github_mirrors

def prepare_github_mirrors(
    namespace: str = "rafagye",
    create_missing: bool = False,
    configure_remotes: bool = False,
    push: bool = False,
    dry_run: bool = True,
) -> dict[str, Any]:
    result = _prepare_github_mirrors_base(
        namespace=namespace,
        create_missing=create_missing,
        configure_remotes=configure_remotes,
        push=push,
        dry_run=dry_run,
    )
    actions = result.get("actions") if isinstance(result.get("actions"), list) else []
    visibility_failures: list[dict[str, Any]] = []

    for action in actions:
        github = str(action.get("github") or "")
        target = str(action.get("target") or "")
        if "/" not in github or not target or not action.get("project_exists_or_created"):
            continue
        owner, repo = github.split("/", 1)
        gh = _github_public_visibility(owner, repo)
        desired = "public" if gh.get("ok") and gh.get("public") else "private"
        current = project_summary(target)
        current_visibility = ((current.get("project") or {}).get("visibility") if isinstance(current.get("project"), dict) else None)
        sync = {
            "github_visibility": gh.get("visibility"),
            "desired_gitlab_visibility": desired,
            "current_gitlab_visibility": current_visibility,
            "changed": False,
            "dry_run": dry_run,
            "fail_closed": desired == "private" and not gh.get("public"),
        }

        if current.get("ok") and current_visibility != desired:
            if dry_run:
                sync["would_change"] = True
                sync["verified"] = False
            else:
                encoded = project_api_path(target)
                changed = _request("PUT", f"/projects/{encoded}", payload={"visibility": desired}, timeout=30)
                sync["changed"] = bool(changed.get("ok"))
                sync["status"] = changed.get("status")
                verified = project_summary(target)
                verified_visibility = ((verified.get("project") or {}).get("visibility") if isinstance(verified.get("project"), dict) else None)
                sync["verified_gitlab_visibility"] = verified_visibility
                sync["verified"] = bool(verified.get("ok")) and verified_visibility == desired
                if not sync["verified"]:
                    visibility_failures.append({
                        "github": github,
                        "target": target,
                        "stage": "visibility_parity",
                        "desired": desired,
                        "result": {k: v for k, v in changed.items() if k != "data"},
                        "verified_visibility": verified_visibility,
                    })
        else:
            sync["verified_gitlab_visibility"] = current_visibility
            sync["verified"] = bool(current.get("ok")) and current_visibility == desired

        action["visibility_sync"] = sync

    if visibility_failures:
        result["ok"] = False
        result.setdefault("failures", []).extend(visibility_failures)
    result["visibility_policy"] = "GitHub public => GitLab public; private/missing/unverified => GitLab private (fail-closed)."
    result["visibility_failures"] = visibility_failures
    _audit("prepare_github_mirrors_visibility_parity", result, {"namespace": namespace, "dry_run": dry_run})
    return result
