"""Pre-admission binding checks: canonical repo, allowlist, honest blocked state."""

from __future__ import annotations

from typing import Any

DEFAULT_OWNER = "Rafa-Innerchispa"

# Bare slugs ChatGPT often sends without Owner/
_KNOWN_REPO_SLUGS: dict[str, str] = {
    "innerops-agentic-platform": f"{DEFAULT_OWNER}/innerops-agentic-platform",
    "inneros-coordination": f"{DEFAULT_OWNER}/innerops-agentic-platform",
    "health-os": f"{DEFAULT_OWNER}/health-os",
    "inneros-autonomous-msp": f"{DEFAULT_OWNER}/inneros-autonomous-msp",
    "inneros-buildings-access-one": f"{DEFAULT_OWNER}/inneros-buildings-access-one",
    "ghostbridge-kiroween-2026": f"{DEFAULT_OWNER}/ghostbridge-kiroween-2026",
    "inneros-service-ops": f"{DEFAULT_OWNER}/inneros-service-ops",
}


def canonicalize_repo_ref(repo: str | None) -> str | None:
    if not repo:
        return None
    ref = str(repo).strip().rstrip("/")
    if not ref:
        return None
    for prefix in ("https://github.com/", "http://github.com/", "git@github.com:"):
        if ref.lower().startswith(prefix):
            ref = ref[len(prefix) :]
            break
    if ref.endswith(".git"):
        ref = ref[:-4]
    if "/" not in ref:
        mapped = _KNOWN_REPO_SLUGS.get(ref.lower())
        if mapped:
            return mapped
    return ref or None


def requires_worktree_binding(task: dict[str, Any]) -> bool:
    from inneros_core_runtime import ops_task_admission as ota
    from inneros_core_runtime import ops_worktree_policy as owp

    if owp.worktree_explicitly_optional(task):
        return False
    if ota.looks_like_github_capability_ops(task):
        return False
    lane = str(task.get("execution_lane") or "").strip().lower()
    if lane in {"device_fabric", "capability_runtime", "email_intelligence"}:
        return False
    task_class = str(task.get("task_class") or "").strip().lower()
    if task_class in {"operational", "verification", "business_ops", "read_only"}:
        payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
        if payload.get("repo_optional") is True:
            return False
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("worktree_required") is False:
        return False
    return task_class == "coding" or bool(str(task.get("repo") or "").strip())


def _repo_registry_check(repo: str) -> str | None:
    """Return blocker code or None if registry accepts repo."""
    try:
        from inneros_core_runtime import local_execution_plane as lep

        lep._repo_config(repo)
        return None
    except ValueError as exc:
        return str(exc) or "repo_must_be_owner_name"
    except PermissionError as exc:
        return str(exc) or "repo_not_allowlisted"
    except Exception:
        return None


def validate_ops_binding(task: dict[str, Any]) -> dict[str, Any]:
    """Fail-closed binding validation before owner auth / claim projection."""
    doc = dict(task)
    repo_raw = str(doc.get("repo") or "").strip()
    canonical = canonicalize_repo_ref(repo_raw) if repo_raw else None
    blockers: list[dict[str, str]] = []

    if canonical and canonical != repo_raw:
        doc["repo"] = canonical
        payload = dict(doc.get("payload") or {})
        payload["canonical_repo"] = canonical
        payload["repo_slug_raw"] = repo_raw
        doc["payload"] = payload

    if not requires_worktree_binding(doc):
        return {"ok": True, "executable": True, "blockers": [], "task": doc}

    repo = str(doc.get("repo") or "").strip()
    if not repo:
        try:
            from inneros_core_runtime.ops_execution_coherence import infer_coordination_repo

            inferred = infer_coordination_repo(doc)
        except Exception:
            inferred = None
        if inferred:
            doc["repo"] = inferred
            payload = dict(doc.get("payload") or {})
            payload["canonical_repo"] = inferred
            payload["repo_inferred_reason"] = "inneros_coordination_default"
            doc["payload"] = payload
            repo = inferred
    if not repo:
        blockers.append({"code": "missing_repo_binding", "detail": "coding/worktree task without repo"})
    elif "/" not in repo:
        blockers.append({"code": "repo_must_be_owner_name", "repo": repo})
    else:
        code = _repo_registry_check(repo)
        if code:
            blockers.append({"code": code, "repo": repo})

    return {
        "ok": not blockers,
        "executable": not blockers,
        "blockers": blockers,
        "task": doc,
    }


_STALE_BINDING_TERMINAL = frozenset(
    {"completed", "cancelled", "superseded", "failed", "rejected"}
)


def repair_stale_binding_validations(*, limit: int = 20, db: Any | None = None) -> dict[str, Any]:
    """Persist a fresh validate_ops_binding when repo arrived after create-time blockers."""
    from raphiia_openai import mongo_store

    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from inneros_core_runtime.execution_binding import (
        live_claim_projection_updates,
        overlay_live_binding,
    )

    coll_db = db if db is not None else mongo_store.get_db()
    coll = coll_db[OPS_TASKS_COL]
    rows = list(
        coll.find(
            {
                "status": {"$nin": sorted(_STALE_BINDING_TERMINAL)},
                "$or": [
                    {"binding_blockers.0": {"$exists": True}},
                    {"payload.binding_validation.ok": False},
                ],
            },
            {"_id": 0},
        ).limit(max(1, min(int(limit), 50)))
    )
    repaired: list[str] = []
    for task in rows:
        overlaid = overlay_live_binding(task)
        val = (overlaid.get("payload") or {}).get("binding_validation") or {}
        if not val.get("ok"):
            continue
        stored = (task.get("payload") or {}).get("binding_validation") or {}
        stored_blockers = task.get("binding_blockers") or []
        if stored.get("ok") is True and not stored_blockers:
            continue
        tid = str(task.get("task_id") or "").strip()
        if not tid:
            continue
        coll.update_one({"task_id": tid}, live_claim_projection_updates(task))
        repaired.append(tid)
    return {"ok": True, "scanned": len(rows), "repaired": repaired}
