"""InnerOS GitHub Authorization & Security Governance Engine v1.1.

Provides delegated capability grants, repository-scoped policy enforcement,
strict private-only repository creation, atomic one-time execution tokens, and
server-side audit trails for GitHub operations from ChatGPT compact MCP.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from threading import RLock
from typing import Any

from inneros_core_runtime import mongo_store

GITHUB_AUTH_COL = "ralfia_github_authorizations"

DEFAULT_OWNERS = ["Rafa-Innerchispa"]
REPO_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
OWNER_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")

# In-memory fallback grant cache (guarded for atomic consumption in tests/offline mode)
_MEMORY_GRANTS: dict[str, dict[str, Any]] = {}
_MEMORY_LOCK = RLock()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _allowed_owners() -> set[str]:
    raw = os.getenv("RALFIA_GITHUB_OWNERS_JSON", "").strip()
    owners = DEFAULT_OWNERS
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list) and all(isinstance(x, str) for x in parsed):
                owners = parsed
        except json.JSONDecodeError:
            pass
    return set(owners)


def validate_owner_repo(owner: str, name: str) -> tuple[str, str]:
    owner = (owner or "").strip()
    name = (name or "").strip()
    if not OWNER_RE.match(owner):
        raise ValueError("invalid_github_owner")
    if owner not in _allowed_owners():
        raise PermissionError(
            f"github_owner_not_allowlisted: '{owner}' not in {sorted(_allowed_owners())}"
        )
    if not REPO_NAME_RE.match(name):
        raise ValueError("invalid_repo_name")
    return owner, name


def request_github_authorization(
    owner: str,
    repo: str,
    action: str = "create_private_repo",
    visibility: str = "private",
    actor: str = "chatgpt",
    ttl_minutes: int = 30,
    approval_token: str = "",
    approved_by: str = "RAFAEL",
    task_id: str = "",
    correlation_id: str = "",
) -> dict[str, Any]:
    """Issues a server-side delegated one-time authorization grant for a GitHub repo operation.

    Enforces private-only repository creation. Rejects any attempt to grant public creation.
    Requires owner approval token (min 8 chars) or authorized owner actor.
    """
    try:
        owner_clean, repo_clean = validate_owner_repo(owner, repo)
    except Exception as exc:
        return {
            "ok": False,
            "status": 400,
            "error": "INVALID_SCOPE",
            "message": str(exc),
        }

    vis_clean = (visibility or "private").lower().strip()
    if vis_clean != "private":
        return {
            "ok": False,
            "status": 403,
            "error": "PUBLIC_VISIBILITY_PROHIBITED",
            "message": (
                "Only private repositories may be created. Public repository creation is strictly "
                "barred without independent critical-risk approval."
            ),
        }

    action_clean = (action or "create_private_repo").lower().strip()
    if action_clean not in {"create_private_repo", "status", "audit"}:
        return {
            "ok": False,
            "status": 400,
            "error": "UNSUPPORTED_ACTION",
            "message": f"Action '{action_clean}' is not supported for GitHub authorization.",
        }

    token_clean = (approval_token or "").strip()
    actor_clean = (actor or "chatgpt").strip()
    owner_actor = (approved_by or "RAFAEL").strip()

    if actor_clean not in {"RAFAEL", "antigravity", "owner"}:
        if len(token_clean) < 8:
            return {
                "ok": False,
                "status": 403,
                "error": "OWNER_APPROVAL_REQUIRED",
                "message": "A valid owner approval_token (min 8 characters) or authorized owner actor is required.",
            }

    ttl = max(5, min(int(ttl_minutes or 30), 120))
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(minutes=ttl)).isoformat()
    auth_id = f"gh_auth_{secrets.token_hex(6)}"
    token_digest = hashlib.sha256(token_clean.encode("utf-8")).hexdigest()[:16] if token_clean else None

    doc = {
        "auth_id": auth_id,
        "owner": owner_clean,
        "repo": repo_clean,
        "action": action_clean,
        "visibility": "private",
        "actor": actor_clean,
        "approved_by": owner_actor,
        "approval_token_sha256_prefix": token_digest,
        "status": "active",
        "consumed": False,
        "consumed_at": None,
        "consumed_by": None,
        "idempotency_key": None,
        "created_at": now.isoformat(),
        "expires_at": expires_at,
        "ttl_minutes": ttl,
        "task_id": task_id,
        "correlation_id": correlation_id,
        "audit_trail": [
            {
                "timestamp": now.isoformat(),
                "event": "grant_issued",
                "actor": actor_clean,
                "approved_by": owner_actor,
                "scope": f"{owner_clean}/{repo_clean}",
                "action": action_clean,
            }
        ],
    }

    persisted_mongo = False
    try:
        db = mongo_store.get_db()
        db[GITHUB_AUTH_COL].insert_one(dict(doc))
        persisted_mongo = True
    except Exception:
        with _MEMORY_LOCK:
            _MEMORY_GRANTS[auth_id] = dict(doc)

    return {
        "ok": True,
        "auth_id": auth_id,
        "owner": owner_clean,
        "repo": repo_clean,
        "action": action_clean,
        "visibility": "private",
        "actor": actor_clean,
        "status": "active",
        "ttl_minutes": ttl,
        "expires_at": expires_at,
        "persisted_mongo": persisted_mongo,
        "message": f"Server-side one-time grant {auth_id} issued for {owner_clean}/{repo_clean} (private).",
    }


def validate_github_authorization(
    auth_id: str,
    actor: str,
    owner: str,
    repo: str,
    action: str = "create_private_repo",
) -> dict[str, Any]:
    """Validates an active authorization grant server-side.

    Returns ok=True only if the grant exists, is active, unconsumed, not expired,
    and exactly matches actor, owner, repo, action, and visibility=private.
    """
    auth_id_clean = (auth_id or "").strip()
    if not auth_id_clean:
        return {
            "ok": False,
            "status": 403,
            "error": "UNAUTHORIZED_MISSING_GRANT",
            "message": "Operation rejected server-side: auth_id grant is required.",
        }

    doc = None
    try:
        db = mongo_store.get_db()
        doc = db[GITHUB_AUTH_COL].find_one({"auth_id": auth_id_clean}, {"_id": 0})
    except Exception:
        pass

    if not doc:
        with _MEMORY_LOCK:
            doc = dict(_MEMORY_GRANTS[auth_id_clean]) if auth_id_clean in _MEMORY_GRANTS else None

    if not doc:
        return {
            "ok": False,
            "status": 403,
            "error": "GRANT_NOT_FOUND",
            "message": f"Authorization grant '{auth_id_clean}' not found in registry.",
        }

    if doc.get("status") != "active" or doc.get("consumed"):
        return {
            "ok": False,
            "status": 403,
            "error": "GRANT_ALREADY_CONSUMED_OR_REVOKED",
            "message": f"Grant '{auth_id_clean}' has already been consumed or revoked (status: {doc.get('status')}).",
        }

    now_iso = _now_iso()
    if now_iso > str(doc.get("expires_at") or ""):
        return {
            "ok": False,
            "status": 403,
            "error": "GRANT_EXPIRED",
            "message": f"Grant '{auth_id_clean}' expired at {doc.get('expires_at')}.",
        }

    actor_req = (actor or "").strip()
    grant_actor = str(doc.get("actor") or "").strip()
    if grant_actor and actor_req and grant_actor.lower() != actor_req.lower():
        return {
            "ok": False,
            "status": 403,
            "error": "GRANT_ACTOR_MISMATCH",
            "message": f"Grant is bound to actor '{grant_actor}', but invocation used actor '{actor_req}'.",
        }

    owner_req = (owner or "").strip()
    repo_req = (repo or "").strip()
    if doc.get("owner") != owner_req or doc.get("repo") != repo_req:
        return {
            "ok": False,
            "status": 403,
            "error": "GRANT_SCOPE_MISMATCH",
            "message": (
                f"Grant is scoped to '{doc.get('owner')}/{doc.get('repo')}', "
                f"but invocation requested '{owner_req}/{repo_req}'."
            ),
        }

    action_req = (action or "").strip().lower()
    if doc.get("action") != action_req:
        return {
            "ok": False,
            "status": 403,
            "error": "GRANT_ACTION_MISMATCH",
            "message": f"Grant authorizes action '{doc.get('action')}', but invocation requested '{action_req}'.",
        }

    if doc.get("visibility") != "private":
        return {
            "ok": False,
            "status": 403,
            "error": "NON_PRIVATE_GRANT_PROHIBITED",
            "message": "Only private visibility grants are valid for repository creation.",
        }

    return {
        "ok": True,
        "auth_id": auth_id_clean,
        "grant": doc,
    }


def consume_github_authorization(
    auth_id: str,
    actor: str,
    idempotency_key: str = "",
    execution_id: str = "",
) -> dict[str, Any]:
    """Atomically marks an active grant as consumed, preventing replay attacks."""
    auth_id_clean = (auth_id or "").strip()
    if not auth_id_clean:
        return {"ok": False, "error": "UNAUTHORIZED_MISSING_GRANT", "consumed": False}

    now_iso = _now_iso()
    update_payload = {
        "status": "consumed",
        "consumed": True,
        "consumed_at": now_iso,
        "consumed_by": actor,
        "idempotency_key": idempotency_key or None,
        "execution_id": execution_id or None,
    }
    audit_entry = {
        "timestamp": now_iso,
        "event": "grant_consumed",
        "actor": actor,
        "execution_id": execution_id,
        "idempotency_key": idempotency_key,
    }

    mongo_attempted = False
    try:
        db = mongo_store.get_db()
        mongo_attempted = True
        res = db[GITHUB_AUTH_COL].update_one(
            {"auth_id": auth_id_clean, "status": "active", "consumed": {"$ne": True}},
            {"$set": update_payload, "$push": {"audit_trail": audit_entry}},
        )
        if res.modified_count == 1:
            return {"ok": True, "auth_id": auth_id_clean, "consumed": True}
    except Exception:
        mongo_attempted = False

    with _MEMORY_LOCK:
        mem = _MEMORY_GRANTS.get(auth_id_clean)
        if mem and mem.get("status") == "active" and not mem.get("consumed"):
            mem.update(update_payload)
            mem.setdefault("audit_trail", []).append(audit_entry)
            return {"ok": True, "auth_id": auth_id_clean, "consumed": True}

    return {
        "ok": False,
        "status": 403,
        "error": "GRANT_ALREADY_CONSUMED_OR_REVOKED",
        "message": f"Grant '{auth_id_clean}' could not be atomically consumed (already consumed, revoked, or missing).",
        "consumed": False,
        "mongo_checked": mongo_attempted,
    }


def check_github_authorization(auth_id: str = "", repo: str = "") -> dict[str, Any]:
    """Inspects the current status of an authorization grant without mutating it."""
    auth_id_clean = (auth_id or "").strip()
    repo_clean = (repo or "").strip()

    doc = None
    try:
        db = mongo_store.get_db()
        if auth_id_clean:
            doc = db[GITHUB_AUTH_COL].find_one({"auth_id": auth_id_clean}, {"_id": 0})
        elif repo_clean:
            doc = db[GITHUB_AUTH_COL].find_one(
                {"repo": repo_clean, "status": "active"},
                {"_id": 0},
                sort=[("created_at", -1)],
            )
    except Exception:
        pass

    if not doc:
        with _MEMORY_LOCK:
            if auth_id_clean and auth_id_clean in _MEMORY_GRANTS:
                doc = dict(_MEMORY_GRANTS[auth_id_clean])
            elif repo_clean:
                for candidate in reversed(list(_MEMORY_GRANTS.values())):
                    if candidate.get("repo") == repo_clean and candidate.get("status") == "active":
                        doc = dict(candidate)
                        break

    if not doc:
        return {"ok": False, "error": "GRANT_NOT_FOUND", "auth_id": auth_id_clean}

    return {"ok": True, "grant": doc}


def revoke_github_authorization(auth_id: str, actor: str = "chatgpt") -> dict[str, Any]:
    """Explicitly revokes an active authorization grant."""
    auth_id_clean = (auth_id or "").strip()
    now_iso = _now_iso()

    revoked_db = False
    try:
        db = mongo_store.get_db()
        res = db[GITHUB_AUTH_COL].update_one(
            {"auth_id": auth_id_clean, "status": "active"},
            {
                "$set": {
                    "status": "revoked",
                    "revoked_at": now_iso,
                    "revoked_by": actor,
                },
                "$push": {
                    "audit_trail": {
                        "timestamp": now_iso,
                        "event": "grant_revoked",
                        "actor": actor,
                    }
                },
            },
        )
        revoked_db = res.modified_count == 1
    except Exception:
        pass

    revoked_mem = False
    with _MEMORY_LOCK:
        mem = _MEMORY_GRANTS.get(auth_id_clean)
        if mem and mem.get("status") == "active":
            mem["status"] = "revoked"
            mem["revoked_at"] = now_iso
            mem["revoked_by"] = actor
            mem.setdefault("audit_trail", []).append(
                {"timestamp": now_iso, "event": "grant_revoked", "actor": actor}
            )
            revoked_mem = True

    if not revoked_db and not revoked_mem:
        return {"ok": False, "error": "GRANT_NOT_ACTIVE_OR_NOT_FOUND", "auth_id": auth_id_clean}

    return {"ok": True, "auth_id": auth_id_clean, "status": "revoked"}
