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
                "message": (
                    "A valid owner approval_token (min 8 characters) or authenticated owner approval link is required. "
                    "Never fabricate approval_token; call github.repo.authorization.v1 with action='request_owner_approval' "
                    "to generate an authenticated one-time owner approval link."
                ),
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

    if doc.get("status") == "pending_owner_approval":
        return {
            "ok": False,
            "status": 403,
            "error": "GRANT_PENDING_OWNER_APPROVAL",
            "message": f"Grant '{auth_id_clean}' is awaiting authenticated owner approval and cannot be executed yet.",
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


def request_github_owner_approval(
    *,
    owner: str,
    repo: str,
    action: str = "create_private_repo",
    visibility: str = "private",
    actor: str = "chatgpt",
    ttl_minutes: int = 30,
    task_id: str = "",
    correlation_id: str = "",
    notify_owner: bool = True,
) -> dict[str, Any]:
    """Create a pending one-time grant and signed owner approval link (never fabricates approval_token)."""
    try:
        owner_clean, repo_clean = validate_owner_repo(owner, repo)
    except Exception as exc:
        return {"ok": False, "status": 400, "error": "INVALID_SCOPE", "message": str(exc)}

    vis_clean = (visibility or "private").lower().strip()
    if vis_clean != "private":
        return {
            "ok": False,
            "status": 403,
            "error": "PUBLIC_VISIBILITY_PROHIBITED",
            "message": "Only private repositories may be requested for owner approval.",
        }

    action_clean = (action or "create_private_repo").lower().strip()
    if action_clean not in {"create_private_repo"}:
        return {
            "ok": False,
            "status": 400,
            "error": "UNSUPPORTED_ACTION",
            "message": f"Action '{action_clean}' is not supported for owner approval links.",
        }

    actor_clean = (actor or "chatgpt").strip()
    ttl = max(5, min(int(ttl_minutes or 30), 120))
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(minutes=ttl)).isoformat()
    auth_id = f"gh_auth_{secrets.token_hex(6)}"
    nonce = secrets.token_hex(12)

    from inneros_core_runtime.owner_push_tokens import public_base_url, sign_decision

    base = public_base_url()
    approve_tok = sign_decision(task_id=auth_id, nonce=nonce, decision="approve")
    cancel_tok = sign_decision(task_id=auth_id, nonce=nonce, decision="cancel")
    approve_url = f"{base}/owner-ops/github-decide?auth_id={auth_id}&nonce={nonce}&decision=approve&token={approve_tok}"
    cancel_url = f"{base}/owner-ops/github-decide?auth_id={auth_id}&nonce={nonce}&decision=cancel&token={cancel_tok}"

    doc = {
        "auth_id": auth_id,
        "owner": owner_clean,
        "repo": repo_clean,
        "action": action_clean,
        "visibility": "private",
        "actor": actor_clean,
        "approved_by": None,
        "approved_at": None,
        "owner_authorization_channel": None,
        "nonce": nonce,
        "status": "pending_owner_approval",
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
                "event": "owner_approval_requested",
                "actor": actor_clean,
                "scope": f"{owner_clean}/{repo_clean}",
                "action": action_clean,
                "visibility": "private",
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

    notify_result: dict[str, Any] = {"skipped": not notify_owner or bool(os.getenv("PYTEST_CURRENT_TEST"))}
    if notify_owner and not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            from inneros_core_runtime.notifications import inneros_ntfy_client as ntfy

            ntfy_out = ntfy.publish(
                (
                    f"Solicitud de repo PRIVADO GitHub (1 solo uso · TTL {ttl} min)\n"
                    f"Repo: {owner_clean}/{repo_clean}\n"
                    f"Actor: {actor_clean} · Grant: {auth_id}\n"
                    f"Correlación: {correlation_id or '-'}"
                ),
                title=f"GitHub Repo Privado: {repo_clean}",
                tags=["lock", "key"],
                priority="high",
                click=approve_url,
                actions=[
                    {"action": "http", "label": "Aprobar repo privado", "url": approve_url, "clear": True},
                    {"action": "http", "label": "Cancelar", "url": cancel_url, "clear": True},
                ],
                extras={"auth_id": auth_id, "repo": f"{owner_clean}/{repo_clean}", "channel": "inneros_push"},
            )
            notify_result = {"ok": bool(ntfy_out.get("ok")), "channel": "inneros_push", "ntfy_id": ntfy_out.get("id")}
        except Exception as exc:
            notify_result = {"ok": False, "error": str(exc)[:200]}

    return {
        "ok": True,
        "auth_id": auth_id,
        "owner": owner_clean,
        "repo": repo_clean,
        "full_repo": f"{owner_clean}/{repo_clean}",
        "action": action_clean,
        "visibility": "private",
        "actor": actor_clean,
        "status": "pending_owner_approval",
        "ttl_minutes": ttl,
        "expires_at": expires_at,
        "persisted_mongo": persisted_mongo,
        "approve_url": approve_url,
        "cancel_url": cancel_url,
        "owner_notification": notify_result,
        "next_steps": {
            "owner_action": "Owner must open approve_url (or tap Aprobar in InnerOS Push) to activate this one-time private grant.",
            "poll_status": {
                "capability_id": "github.repo.authorization.v1",
                "parameters": {"action": "check", "auth_id": auth_id},
            },
            "create_after_approval": {
                "capability_id": "github.repo.create.private.v1",
                "parameters": {"owner": owner_clean, "name": repo_clean, "auth_id": auth_id, "dry_run": False},
            },
        },
        "message": (
            f"Pending owner approval created ({auth_id}) for private repo {owner_clean}/{repo_clean}. "
            "Execution remains blocked until owner approves via the signed link."
        ),
    }


def decide_github_owner_approval(
    *,
    auth_id: str,
    nonce: str,
    decision: str,
    token: str,
    approved_by: str = "RAFAEL",
    channel: str = "inneros_push",
) -> dict[str, Any]:
    """Authenticate an HMAC-signed owner approval/cancellation click for a pending GitHub grant."""
    auth_id_clean = (auth_id or "").strip()
    nonce_clean = (nonce or "").strip()
    decision_clean = (decision or "").strip().lower()
    if decision_clean not in {"approve", "cancel"}:
        return {"ok": False, "status": 400, "error": "invalid_decision"}

    from inneros_core_runtime.owner_push_tokens import verify_decision

    if not verify_decision(task_id=auth_id_clean, nonce=nonce_clean, decision=decision_clean, token=token):
        return {"ok": False, "status": 403, "error": "invalid_token"}

    now_iso = _now_iso()
    new_status = "active" if decision_clean == "approve" else "revoked"
    event_name = "owner_approved_grant" if decision_clean == "approve" else "owner_cancelled_grant"

    # Lookup first to distinguish expired/already_decided cleanly
    doc = None
    using_mongo = False
    try:
        db = mongo_store.get_db()
        doc = db[GITHUB_AUTH_COL].find_one({"auth_id": auth_id_clean}, {"_id": 0})
        using_mongo = doc is not None
    except Exception:
        pass
    if not doc:
        with _MEMORY_LOCK:
            doc = dict(_MEMORY_GRANTS[auth_id_clean]) if auth_id_clean in _MEMORY_GRANTS else None

    if not doc:
        return {"ok": False, "status": 404, "error": "decision_not_found_or_expired"}
    if doc.get("nonce") != nonce_clean:
        return {"ok": False, "status": 403, "error": "invalid_nonce"}
    if doc.get("status") != "pending_owner_approval":
        return {"ok": False, "status": 409, "error": "decision_already_resolved", "current_status": doc.get("status")}
    if now_iso > str(doc.get("expires_at") or ""):
        return {"ok": False, "status": 410, "error": "decision_not_found_or_expired"}

    patch = {
        "status": new_status,
        "approved_by": approved_by if decision_clean == "approve" else None,
        "approved_at": now_iso if decision_clean == "approve" else None,
        "revoked_at": now_iso if decision_clean == "cancel" else None,
        "revoked_by": approved_by if decision_clean == "cancel" else None,
        "owner_authorization_channel": channel,
    }
    audit_entry = {
        "timestamp": now_iso,
        "event": event_name,
        "approved_by": approved_by,
        "channel": channel,
        "scope": f"{doc.get('owner')}/{doc.get('repo')}",
    }

    updated = False
    if using_mongo:
        try:
            db = mongo_store.get_db()
            res = db[GITHUB_AUTH_COL].update_one(
                {"auth_id": auth_id_clean, "nonce": nonce_clean, "status": "pending_owner_approval"},
                {"$set": patch, "$push": {"audit_trail": audit_entry}},
            )
            updated = res.modified_count == 1
        except Exception:
            updated = False
    else:
        with _MEMORY_LOCK:
            mem = _MEMORY_GRANTS.get(auth_id_clean)
            if mem and mem.get("nonce") == nonce_clean and mem.get("status") == "pending_owner_approval":
                mem.update(patch)
                mem.setdefault("audit_trail", []).append(audit_entry)
                updated = True

    if not updated:
        return {"ok": False, "status": 409, "error": "decision_already_resolved"}

    return {
        "ok": True,
        "auth_id": auth_id_clean,
        "decision": decision_clean,
        "status": new_status,
        "owner": doc.get("owner"),
        "repo": doc.get("repo"),
        "full_repo": f"{doc.get('owner')}/{doc.get('repo')}",
        "actor": doc.get("actor"),
        "visibility": doc.get("visibility"),
        "expires_at": doc.get("expires_at"),
        "approved_by": approved_by if decision_clean == "approve" else None,
        "channel": channel,
    }
