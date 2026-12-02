"""Capability Gateway GitHub Provider registration.

Exposes governed GitHub capabilities to InnerOS capability router, capability_search,
and the bounded chatgpt_compact MCP surface.
Enforces server-side one-time authorization grants, private-only creation, preview/dry-run,
idempotency, visibility verification, and immutable audit logs.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from inneros_core_runtime import github_authorization as gh_auth
from inneros_core_runtime import local_github_plane


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ----------------------------------------------------------------------
# 1. Manifest: github.repo.status.v1 (READ)
# ----------------------------------------------------------------------
GITHUB_REPO_STATUS_MANIFEST: Dict[str, Any] = {
    "capability_id": "github.repo.status.v1",
    "version": "1.0.0",
    "title": "GitHub Repository Status & Inspection",
    "domain": "developer_tools",
    "risk_class": "low",
    "mode": "read_only",
    "description": (
        "Audited read-only query tool for GitHub repositories: check existence, visibility (is_private), "
        "default branch, and repository URL without mutations. Safe for ChatGPT inspection."
    ),
    "keywords": ["github", "github.repo", "git", "repo", "repository", "status", "visibility", "inspect", "check"],
    "parameters_schema": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Repository name (e.g. 'inneros-buildings-access-one')"},
            "owner": {"type": "string", "default": "Rafa-Innerchispa", "description": "GitHub owner or organization"},
            "check_cli": {"type": "boolean", "default": False, "description": "Whether to also return gh CLI auth status"},
        },
        "required": ["name"],
        "additionalProperties": False,
    },
    "required_scopes": ["ralfia:read"],
}


def github_repo_status_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Inspect repository existence and visibility without mutations."""
    name = str(parameters.get("name") or "").strip()
    owner = str(parameters.get("owner") or "Rafa-Innerchispa").strip()
    check_cli = bool(parameters.get("check_cli", False))

    if not name:
        return {"ok": False, "error": "MISSING_REPO_NAME", "message": "Parameter 'name' is required."}

    try:
        owner_clean, name_clean = gh_auth.validate_owner_repo(owner, name)
    except Exception as exc:
        return {"ok": False, "error": "INVALID_SCOPE", "message": str(exc)}

    full = f"{owner_clean}/{name_clean}"
    gh_path = local_github_plane.shutil_which("gh")
    if not gh_path:
        return {"ok": False, "error": "GH_CLI_NOT_FOUND", "message": "gh CLI is not available in PATH."}

    view = local_github_plane._run(
        [gh_path, "repo", "view", full, "--json", "nameWithOwner,url,isPrivate,defaultBranchRef,description"],
        timeout=30,
    )

    result: Dict[str, Any] = {
        "ok": True,
        "repo": full,
        "owner": owner_clean,
        "name": name_clean,
    }

    if view["ok"]:
        try:
            data = json.loads(view["stdout"])
            result.update(
                {
                    "exists": True,
                    "url": data.get("url"),
                    "private": bool(data.get("isPrivate")),
                    "default_branch": (data.get("defaultBranchRef") or {}).get("name", "main"),
                    "description": data.get("description", ""),
                }
            )
        except json.JSONDecodeError:
            result.update({"exists": True, "raw": view["stdout"]})
    else:
        result.update(
            {
                "exists": False,
                "message": f"Repository '{full}' does not exist on GitHub or is not accessible.",
            }
        )

    if check_cli:
        result["cli_status"] = local_github_plane.github_status()

    return result


# ----------------------------------------------------------------------
# 2. Manifest: github.repo.create.private.v1 (WRITE)
# ----------------------------------------------------------------------
GITHUB_REPO_CREATE_PRIVATE_MANIFEST: Dict[str, Any] = {
    "capability_id": "github.repo.create.private.v1",
    "version": "1.0.0",
    "title": "Governed Private GitHub Repository Creation",
    "domain": "developer_tools",
    "risk_class": "high",
    "mode": "gated_mutation",
    "description": (
        "Governed server-side creation of PRIVATE GitHub repositories. Enforces private=True strictly "
        "(rejects public creation). Requires a valid, unconsumed server-side one-time authorization grant "
        "bound to actor, owner, repo, and action. Deny-by-default, preview/dry-run support, "
        "idempotency enforcement, visibility verification, and audit receipts."
    ),
    "keywords": ["github", "github.repo", "git", "repo", "repository", "create", "private", "governed", "authorization"],
    "parameters_schema": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Repository name (e.g. 'inneros-buildings-access-one')"},
            "owner": {"type": "string", "default": "Rafa-Innerchispa", "description": "GitHub owner or organization"},
            "description": {"type": "string", "default": "", "description": "Repository description"},
            "auth_id": {"type": "string", "description": "Server-side one-time authorization grant ID"},
            "dry_run": {"type": "boolean", "default": False, "description": "Preview plan without making mutations"},
            "actor": {"type": "string", "default": "chatgpt", "description": "Invoking actor ID"},
            "task_id": {"type": "string", "default": "manual", "description": "Correlation ops task ID"},
            "correlation_id": {"type": "string", "default": "manual", "description": "Tracing correlation ID"},
            "homepage": {"type": "string", "description": "Optional repository homepage URL"},
        },
        "required": ["name"],
        "additionalProperties": False,
    },
    "required_scopes": ["ralfia:agents"],
}


def github_repo_create_private_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Execute governed private repository creation with server-side grant enforcement."""
    # Reject any attempt to bypass private-only policy via extra flags
    if parameters.get("private") is False or str(parameters.get("visibility") or "private").lower().strip() != "private":
        return {
            "ok": False,
            "status": 403,
            "error": "PUBLIC_CREATION_FORBIDDEN",
            "message": "github.repo.create.private.v1 strictly enforces private=True; public creation is forbidden.",
        }

    name = str(parameters.get("name") or "").strip()
    owner = str(parameters.get("owner") or "Rafa-Innerchispa").strip()
    description = str(parameters.get("description") or "").strip()
    homepage = parameters.get("homepage")
    auth_id = str(parameters.get("auth_id") or "").strip()
    dry_run = bool(parameters.get("dry_run", False))
    actor = str(parameters.get("actor") or context.get("actor") or "chatgpt").strip()
    task_id = str(parameters.get("task_id") or context.get("task_id") or "manual").strip()
    correlation_id = str(parameters.get("correlation_id") or context.get("correlation_id") or "manual").strip()

    if not name:
        return {"ok": False, "error": "MISSING_REPO_NAME", "message": "Parameter 'name' is required."}

    try:
        owner_clean, name_clean = gh_auth.validate_owner_repo(owner, name)
    except Exception as exc:
        return {"ok": False, "error": "INVALID_SCOPE", "message": str(exc)}

    full = f"{owner_clean}/{name_clean}"

    # Preview / dry-run path (strictly read-only, never consumes grant or mutates GitHub)
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "action": "create_private_repo",
            "repo": full,
            "owner": owner_clean,
            "name": name_clean,
            "visibility": "private",
            "enforced_private": True,
            "description": description,
            "auth_required": True,
            "message": (
                f"Dry-run simulation successful for {full}. "
                "To execute, supply an active server-side auth_id grant via github.repo.authorization.v1."
            ),
        }

    # Strict server-side authorization validation (deny-by-default)
    auth_val = gh_auth.validate_github_authorization(
        auth_id=auth_id,
        actor=actor,
        owner=owner_clean,
        repo=name_clean,
        action="create_private_repo",
    )
    if not auth_val.get("ok"):
        return {
            "ok": False,
            "status": 403,
            "error": auth_val.get("error", "UNAUTHORIZED"),
            "message": auth_val.get("message", "Server-side authorization grant is missing or invalid."),
            "repo": full,
            "required_action": "Request a server-side grant via github.repo.authorization.v1 before invoking creation.",
        }

    # Atomically consume one-time grant BEFORE any external write to prevent replay attacks
    exec_id = f"exec_gh_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(3)}"
    consumed = gh_auth.consume_github_authorization(
        auth_id=auth_id,
        actor=actor,
        idempotency_key=f"idemp_{full}",
        execution_id=exec_id,
    )
    if not consumed.get("ok"):
        return {
            "ok": False,
            "status": 403,
            "error": consumed.get("error", "GRANT_ALREADY_CONSUMED_OR_REVOKED"),
            "message": consumed.get("message", "Authorization grant could not be atomically consumed."),
            "repo": full,
        }

    # Idempotency check: if repository already exists, never duplicate or accidentally accept public visibility
    pre_status = github_repo_status_handler({"owner": owner_clean, "name": name_clean}, {})
    if pre_status.get("ok") and pre_status.get("exists"):
        if not pre_status.get("private"):
            return {
                "ok": False,
                "status": 409,
                "error": "REPO_EXISTS_PUBLIC",
                "repo": full,
                "url": pre_status.get("url"),
                "verified_private": False,
                "verified_exists": True,
                "auth_id": auth_id,
                "execution_id": exec_id,
                "completed_at": _now_iso(),
                "message": f"Repository '{full}' already exists with PUBLIC visibility; private-only invariant violated.",
            }
        return {
            "ok": True,
            "idempotent": True,
            "already_exists": True,
            "repo": full,
            "owner": owner_clean,
            "name": name_clean,
            "url": pre_status.get("url"),
            "private": True,
            "verified_private": True,
            "verified_exists": True,
            "auth_id": auth_id,
            "execution_id": exec_id,
            "completed_at": _now_iso(),
            "message": f"Private repository '{full}' already exists; idempotent receipt returned.",
        }

    # Invoke backend creation with private=True strictly enforced
    creation_result = local_github_plane.create_github_repo(
        owner=owner_clean,
        name=name_clean,
        description=description,
        private=True,
        homepage=homepage,
        actor=actor,
        task_id=task_id,
        correlation_id=correlation_id,
    )

    # Post-creation visibility verification on GitHub
    status_check = github_repo_status_handler({"owner": owner_clean, "name": name_clean}, {})
    creation_result["verified_private"] = bool(status_check.get("private", False)) if status_check.get("exists") else False
    creation_result["verified_exists"] = bool(status_check.get("exists", False))
    creation_result["auth_id"] = auth_id
    creation_result["execution_id"] = exec_id
    creation_result["completed_at"] = _now_iso()

    return creation_result


# ----------------------------------------------------------------------
# 3. Manifest: github.repo.authorization.v1 (GOVERNANCE)
# ----------------------------------------------------------------------
GITHUB_REPO_AUTHORIZATION_MANIFEST: Dict[str, Any] = {
    "capability_id": "github.repo.authorization.v1",
    "version": "1.0.0",
    "title": "GitHub Governed Authorization Grant Manager",
    "domain": "developer_tools",
    "risk_class": "high",
    "mode": "gated_mutation",
    "description": (
        "Manage server-side one-time authorization grants for GitHub repository operations. "
        "Actions: request_owner_approval (creates pending grant + signed owner approval link without fabricating tokens), "
        "request (with legitimate owner token), check, revoke. Strictly enforces private visibility and binds "
        "actor, owner, repo name, action, and TTL."
    ),
    "keywords": ["github", "github.repo", "authorization", "grant", "hitl", "security", "governance", "owner_approval"],
    "parameters_schema": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["request_owner_approval", "request", "check", "revoke"],
                "description": "Grant action: request_owner_approval, request, check, or revoke",
            },
            "name": {"type": "string", "description": "Target repository name"},
            "owner": {"type": "string", "default": "Rafa-Innerchispa", "description": "GitHub owner"},
            "visibility": {"type": "string", "default": "private", "enum": ["private"], "description": "Enforced private visibility"},
            "auth_id": {"type": "string", "description": "Existing authorization grant ID to check or revoke"},
            "approval_token": {"type": "string", "description": "Owner approval token (min 8 chars, required for request)"},
            "actor": {"type": "string", "default": "chatgpt", "description": "Requesting actor"},
            "ttl_minutes": {"type": "integer", "default": 30, "description": "TTL in minutes (5 to 120)"},
            "task_id": {"type": "string", "description": "Correlation task ID"},
            "correlation_id": {"type": "string", "description": "Tracing correlation ID"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
    "required_scopes": ["ralfia:agents"],
}


def github_repo_authorization_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Handle grant lifecycle: request, check, revoke."""
    action = str(parameters.get("action") or "check").strip().lower()
    auth_id = str(parameters.get("auth_id") or "").strip()
    name = str(parameters.get("name") or "").strip()
    owner = str(parameters.get("owner") or "Rafa-Innerchispa").strip()
    visibility = str(parameters.get("visibility") or "private").strip()
    actor = str(parameters.get("actor") or context.get("actor") or "chatgpt").strip()
    approval_token = str(parameters.get("approval_token") or "").strip()
    ttl_minutes = int(parameters.get("ttl_minutes") or 30)
    task_id = str(parameters.get("task_id") or context.get("task_id") or "").strip()
    correlation_id = str(parameters.get("correlation_id") or context.get("correlation_id") or "").strip()

    if action == "request_owner_approval":
        if not name:
            return {
                "ok": False,
                "error": "MISSING_REPO_NAME",
                "message": "Parameter 'name' is required to request owner approval for a private repo grant.",
            }
        return gh_auth.request_github_owner_approval(
            owner=owner,
            repo=name,
            action="create_private_repo",
            visibility=visibility,
            actor=actor,
            ttl_minutes=ttl_minutes,
            task_id=task_id,
            correlation_id=correlation_id,
        )
    if action == "request":
        if not name:
            return {"ok": False, "error": "MISSING_REPO_NAME", "message": "Parameter 'name' is required to request a grant."}
        return gh_auth.request_github_authorization(
            owner=owner,
            repo=name,
            action="create_private_repo",
            visibility=visibility,
            actor=actor,
            ttl_minutes=ttl_minutes,
            approval_token=approval_token,
            task_id=task_id,
            correlation_id=correlation_id,
        )
    if action == "check":
        return gh_auth.check_github_authorization(auth_id=auth_id, repo=name)
    if action == "revoke":
        if not auth_id:
            return {"ok": False, "error": "MISSING_AUTH_ID", "message": "Parameter 'auth_id' is required to revoke a grant."}
        return gh_auth.revoke_github_authorization(auth_id=auth_id, actor=actor)
    return {"ok": False, "error": "UNKNOWN_ACTION", "message": f"Action '{action}' is not supported."}


# ----------------------------------------------------------------------
# 4. Manifest: github.repo.visibility.v1 (HIGH RISK / MUTATION)
# ----------------------------------------------------------------------
GITHUB_REPO_VISIBILITY_MANIFEST: Dict[str, Any] = {
    "capability_id": "github.repo.visibility.v1",
    "version": "1.0.0",
    "title": "GitHub Repository Visibility Governance (Critical Risk)",
    "domain": "developer_tools",
    "risk_class": "critical",
    "mode": "gated_mutation",
    "description": (
        "Governs repository visibility transitions. Changing visibility to PUBLIC is strictly barred "
        "by default and requires independent high-risk owner approval and secrets audit. Deny-by-default."
    ),
    "keywords": ["github", "github.repo", "visibility", "public", "private", "high_risk", "security"],
    "parameters_schema": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Repository name"},
            "owner": {"type": "string", "default": "Rafa-Innerchispa", "description": "GitHub owner"},
            "target_visibility": {"type": "string", "enum": ["private", "public"], "description": "Desired visibility"},
            "high_risk_owner_token": {"type": "string", "description": "High-risk owner token for public transition"},
        },
        "required": ["name", "target_visibility"],
        "additionalProperties": False,
    },
    "required_scopes": ["ralfia:owner"],
}


def github_repo_visibility_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Strictly bars unauthorized public visibility transitions."""
    name = str(parameters.get("name") or "").strip()
    owner = str(parameters.get("owner") or "Rafa-Innerchispa").strip()
    target_vis = str(parameters.get("target_visibility") or "private").lower().strip()
    token = str(parameters.get("high_risk_owner_token") or "").strip()

    try:
        owner_clean, name_clean = gh_auth.validate_owner_repo(owner, name)
    except Exception as exc:
        return {"ok": False, "status": 400, "error": "INVALID_SCOPE", "message": str(exc)}

    if target_vis == "public":
        if not token or len(token) < 16:
            return {
                "ok": False,
                "status": 403,
                "error": "PUBLIC_TRANSITION_FORBIDDEN",
                "repo": f"{owner_clean}/{name_clean}",
                "message": (
                    "Changing repository visibility to PUBLIC is strictly barred without independent "
                    "high-risk owner approval and comprehensive secrets audit."
                ),
            }

    return {
        "ok": True,
        "repo": f"{owner_clean}/{name_clean}",
        "target_visibility": target_vis,
        "enforced_private_default": True,
        "message": f"Visibility policy evaluated for '{owner_clean}/{name_clean}' -> '{target_vis}'.",
    }


# ----------------------------------------------------------------------
# Registration Function
# ----------------------------------------------------------------------
def register_github_capabilities(register_capability: Optional[Callable] = None) -> int:
    """Register all 4 GitHub governed capabilities into the Capability Gateway."""
    if register_capability is None:
        from inneros_core_runtime import capability_gateway as cg

        register_capability = cg.register_capability

    specs = (
        (GITHUB_REPO_STATUS_MANIFEST, github_repo_status_handler),
        (GITHUB_REPO_CREATE_PRIVATE_MANIFEST, github_repo_create_private_handler),
        (GITHUB_REPO_AUTHORIZATION_MANIFEST, github_repo_authorization_handler),
        (GITHUB_REPO_VISIBILITY_MANIFEST, github_repo_visibility_handler),
    )
    for manifest, handler in specs:
        register_capability(manifest, handler)
    return len(specs)
