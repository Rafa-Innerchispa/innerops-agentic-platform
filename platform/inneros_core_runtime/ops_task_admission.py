"""Normalize ops admission so tasks land on the correct execution plane (systemic, not per-task patches)."""

from __future__ import annotations

import re
from typing import Any

DEVICE_FABRIC_MARKERS = (
    "device fabric",
    "device_fabric",
    "entrapass",
    "kantech",
    "bellini iii",
    "bellini iii-iv",
    "bellini i-ii",
    "solo lectura",
    "read-only",
    "read only",
    "preflight",
    "capacidades del device",
    "fabric de dispositivos",
)
HOME_OPS_MARKERS = (
    "home assistant",
    "encender",
    "apagar",
    "luces",
    "luz ",
    "light ",
    "ha ",
    "kasa",
    "broadlink",
    "enciende",
    "apaga",
)
IMPLEMENTATION_MARKERS = (
    "implement",
    "implementar",
    "patch",
    "fix ",
    "arreglar",
    "deploy",
    "merge",
    "pull request",
    "refactor",
)
GITHUB_CAPABILITY_MARKERS = (
    "github.repo",
    "capability_gateway",
    "capability.invoke",
    "restaurar capacidad",
    "regresión mcp",
    "regresion mcp",
    "capacidad directa",
    "repo.create",
    "create.private",
    "crear repo privado",
    "creación privada github",
    "creacion privada github",
    "mcp-capability",
    "capability.mutation",
)


def _haystack(task: dict[str, Any]) -> str:
    parts = [
        str(task.get("title") or ""),
        str(task.get("objective") or ""),
        str(task.get("correlation_id") or ""),
        str((task.get("payload") or {}).get("intent") or ""),
    ]
    return " ".join(parts).lower()


def looks_like_home_or_runtime_ops(task: dict[str, Any]) -> bool:
    from inneros_core_runtime import ops_execution_class as oec

    if oec.is_queue_e2e_canary(task):
        return False
    if oec.is_delivery_media_task(task):
        return False
    if str(task.get("task_class") or "").lower() == "verification":
        return False
    no_repo = not str(task.get("repo") or "").strip()
    # HA control without a git repo is runtime ops even if the envelope was
    # stamped onto an IDE lane (antigravity_interactive + task_class=coding).
    if oec.is_home_assistant_control(task) and no_repo:
        text = _haystack(task)
        if re.search(r"github\.com/|Rafa-Innerchispa/", text, re.I) and any(
            m in text for m in IMPLEMENTATION_MARKERS
        ):
            return False
        return True
    if oec.is_agentic_spend_task(task):
        return False
    if oec.is_home_assistant_control(task):
        return True
    text = _haystack(task)
    if not any(marker in text for marker in HOME_OPS_MARKERS):
        return False
    if re.search(r"github\.com/|Rafa-Innerchispa/", text, re.I) and any(
        m in text for m in IMPLEMENTATION_MARKERS
    ):
        return False
    return True


def looks_like_github_capability_ops(task: dict[str, Any]) -> bool:
    """GitHub/MCP/capability gateway — sin worktree local obligatorio."""
    text = _haystack(task)
    if any(
        m in text
        for m in (
            "innerops-agentic-platform",
            "aws_msp.lab_",
            "capability_search",
            "worktree aislado",
            "implementar en repo",
            "hackathon",
        )
    ):
        return False
    if not any(marker in text for marker in GITHUB_CAPABILITY_MARKERS):
        return False
    # Cambios de código en worktree (PR, patch en repo) siguen necesitando repo.
    if any(marker in text for marker in ("abrir pr", "pull request", "merge ", "worktree", "git commit", "patch en repo")):
        if not any(m in text for m in ("github.repo", "capability_gateway", "restaurar capacidad", "regresión mcp", "regresion mcp")):
            return False
    return True


def _apply_no_worktree_capability(
    doc: dict[str, Any],
    *,
    reason: str,
    capability_plane: str,
    keep_agentic_lane: bool = True,
) -> dict[str, Any]:
    from inneros_core_runtime import ops_worktree_policy as owp

    payload = dict(doc.get("payload") or {})
    payload["repo_optional"] = True
    payload["worktree_required"] = False
    payload["capability_plane"] = capability_plane
    doc["payload"] = payload
    doc["runtime_profile"] = doc.get("runtime_profile") or "capability_mutation_gated"
    if not keep_agentic_lane:
        doc["execution_lane"] = "capability_runtime"
        doc["task_class"] = "operational"
    doc["admission_normalized"] = reason
    clean = owp.sanitize_repo_field(doc)
    if clean:
        doc["repo"] = clean
    else:
        doc.pop("repo", None)
    return doc


def looks_like_device_fabric_read(task: dict[str, Any]) -> bool:
    text = _haystack(task)
    if not any(marker in text for marker in DEVICE_FABRIC_MARKERS):
        return False
    return not any(marker in text for marker in IMPLEMENTATION_MARKERS)


_AGENTIC_PROTECTED_LANES = frozenset({
    "local_dev_swarm",
    "cursor_interactive",
    "codex_interactive",
    "antigravity_interactive",
    "gemini_interactive",
    "chatgpt_interactive",
    "manual_interactive",
})
"""Lanes that always mean explicit agentic/human execution: keyword
reclassification must never override them (a Dev Swarm probe mentioning
read-only work is not a physical-device read; canary v3 proved the same for
every provider interactive lane). Unprotected lanes (e.g. "internal") keep
the legacy normalize/repair behavior, covered by existing tests."""

_WRITE_TASK_CLASSES = frozenset({
    "coding",
    "code_review",
    "refactor",
    "tests",
    "build",
    "deployment",
    "implementation",
})
_DEV_SWARM_TRANSPORT_PROVIDERS = frozenset({"dev_swarm", "local-dev-swarm", "local-amd-5"})


def _dev_swarm_transport(task: dict[str, Any]) -> bool:
    lane = str(task.get("execution_lane") or "").strip().lower()
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if not lane:
        lane = str(payload.get("execution_lane") or "").strip().lower()
    assignee = str(task.get("assignee") or "").strip().lower()
    prov = str(task.get("preferred_provider") or "").strip().lower()
    tags = {str(item).lower() for item in task.get("tags") or []}
    return (
        lane == "local_dev_swarm"
        or assignee == "dev_swarm"
        or prov in _DEV_SWARM_TRANSPORT_PROVIDERS
        or "local_dev_swarm" in tags
    )


def preserves_dev_swarm_development_intent(task: dict[str, Any]) -> bool:
    """Keyword filters for email/finance must not demote explicit Dev Swarm coding orders."""
    from inneros_core_runtime import ops_execution_class as oec

    if not _dev_swarm_transport(task):
        return False
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    tclass = str(task.get("task_class") or "").strip().lower()
    if tclass in _WRITE_TASK_CLASSES:
        return True
    if oec.is_explicit_coding_task(task):
        return True
    if str(payload.get("execution_profile") or "").strip().lower() == "coding":
        return True
    if payload.get("studio_coding") is True:
        return True
    if str(payload.get("admission_profile_override") or "").strip().lower() == "coding":
        return True
    if str(task.get("repo") or "").strip() and any(marker in _haystack(task) for marker in IMPLEMENTATION_MARKERS):
        return True
    return False


def email_ops_backlog_hijack_repair_eligible(task: dict[str, Any]) -> bool:
    """After hygiene forced agent_ops, recover tasks that were local Dev Swarm coding."""
    bucket = task.get("cleanup_bucket") or task.get("coordination_bucket")
    if bucket != "email_ops_backlog":
        return False
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    assignee = str(task.get("assignee") or "").strip().lower()
    prov = str(task.get("preferred_provider") or "").strip().lower()
    tags = {str(item).lower() for item in task.get("tags") or []}
    if (
        assignee == "dev_swarm"
        or prov in _DEV_SWARM_TRANSPORT_PROVIDERS
        or "local_dev_swarm" in tags
        or str(payload.get("execution_profile") or "").strip().lower() == "coding"
        or payload.get("studio_coding") is True
        or str(payload.get("admission_profile_override") or "").strip().lower() == "coding"
        or bool(str(task.get("repo") or "").strip())
    ):
        return True
    return preserves_dev_swarm_development_intent(
        {
            **task,
            "execution_lane": "local_dev_swarm",
            "task_class": task.get("task_class") or "coding",
        }
    )


def normalize_ops_admission(task: dict[str, Any]) -> dict[str, Any]:
    """Apply admission defaults before Temporal/Mongo persist."""
    from inneros_core_runtime import ops_execution_class as oec

    doc = dict(task)
    if looks_like_github_capability_ops(doc):
        return _apply_no_worktree_capability(
            doc,
            reason="github_capability_no_worktree",
            capability_plane="github_mcp",
            keep_agentic_lane=True,
        )
    if oec.is_queue_e2e_canary(doc):
        doc["task_class"] = str(doc.get("task_class") or "verification").lower()
        payload = dict(doc.get("payload") or {})
        payload["execution_profile"] = "queue_e2e_canary"
        payload["repo_optional"] = True
        payload["worktree_required"] = False
        payload.setdefault("provider_canary", str(doc.get("assignee") or doc.get("preferred_provider") or "antigravity"))
        doc["payload"] = payload
        doc["admission_normalized"] = "queue_e2e_canary"
        return doc
    home_no_repo = looks_like_home_or_runtime_ops(doc) and not str(doc.get("repo") or "").strip()
    coding_override = str((doc.get("payload") or {}).get("admission_profile_override") or "").strip().lower() == "coding"
    if (
        str(doc.get("execution_lane") or "").strip().lower() in _AGENTIC_PROTECTED_LANES
        and not (home_no_repo and not coding_override)
    ):
        payload = dict(doc.get("payload") or {})
        lane = str(doc.get("execution_lane") or "").strip().lower()
        prov = str(doc.get("assignee") or doc.get("preferred_provider") or "").strip().lower()
        if str(payload.get("admission_profile_override") or "").strip().lower() == "coding":
            payload["execution_profile"] = "coding"
            payload["bounded_verify_policy"] = "pytest"
            payload.pop("verify_skip_reason", None)
            doc["payload"] = payload
            doc["admission_normalized"] = doc.get("admission_normalized") or "retry_coding_profile"
            return doc
        tclass = str(doc.get("task_class") or "").strip().lower()
        if (
            tclass in {"coding", "implementation"}
            and oec.is_explicit_coding_task(doc)
            and not oec.is_delivery_media_task(doc)
        ):
            payload["execution_profile"] = "coding"
            payload["bounded_verify_policy"] = "pytest"
            payload.pop("verify_skip_reason", None)
            doc["payload"] = payload
            doc["admission_normalized"] = doc.get("admission_normalized") or f"agentic_coding_{prov or lane or 'ide'}"
            return doc
        if oec.is_delivery_media_task(doc):
            payload["execution_profile"] = "delivery_media"
            payload["bounded_verify_policy"] = "skip_generic_pytest"
            doc["payload"] = payload
            media_prov = prov or "antigravity"
            doc["admission_normalized"] = doc.get("admission_normalized") or f"delivery_media_{media_prov}"
        return doc
    if looks_like_home_or_runtime_ops(doc) and not str(doc.get("repo") or "").strip():
        doc["task_class"] = "operational"
        doc["execution_lane"] = "capability_runtime"
        doc["runtime_profile"] = doc.get("runtime_profile") or "capability_mutation_gated"
        doc["execution_policy"] = doc.get("execution_policy") or "local_first"
        payload = dict(doc.get("payload") or {})
        payload["repo_optional"] = True
        payload["worktree_required"] = False
        doc["payload"] = payload
        doc["admission_normalized"] = "home_runtime_ops_no_repo"
        if doc.get("project_id") and not doc.get("related_project"):
            doc["related_project"] = doc["project_id"]
    if looks_like_device_fabric_read(doc):
        doc["task_class"] = "operational"
        doc["execution_lane"] = "device_fabric"
        doc["runtime_profile"] = doc.get("runtime_profile") or "capability_read"
        doc["execution_policy"] = doc.get("execution_policy") or "read_only"
        doc["assignee"] = str(doc.get("assignee") or "ralfia").lower()
        doc["preferred_provider"] = str(doc.get("preferred_provider") or "ralfia").lower()
        doc["do_not_auto_dispatch"] = True
        payload = dict(doc.get("payload") or {})
        payload["capability_plane"] = "device_fabric"
        payload.setdefault("repo_optional", True)
        doc["payload"] = payload
        doc["admission_normalized"] = "device_fabric_read"
    from inneros_core_runtime import ops_dispatch_policy as odp

    return odp.apply_dispatch_policy(doc)


def _email_ops_backlog_hijack_patch(task: dict[str, Any]) -> dict[str, Any] | None:
    """Undo coordination_backlog_hygiene forcing agent_ops on local Dev Swarm coding."""
    if not email_ops_backlog_hijack_repair_eligible(task):
        return None
    from inneros_core_runtime import ops_dispatch_policy as odp

    doc = dict(task)
    doc["task_class"] = "coding"
    doc["execution_lane"] = "local_dev_swarm"
    doc["execution_policy"] = "local_first"
    assignee = str(task.get("assignee") or "").strip().lower()
    if assignee not in {"dev_swarm", "codex", "cursor"}:
        doc["assignee"] = "dev_swarm"
        doc["preferred_provider"] = "dev_swarm"
    normalized = odp.apply_dispatch_policy(doc)
    patch: dict[str, Any] = {}
    for key in (
        "task_class",
        "execution_policy",
        "execution_lane",
        "runtime_profile",
        "preferred_model",
        "effective_model",
        "do_not_auto_dispatch",
        "payload",
        "admission_normalized",
        "dispatch_policy_revision",
        "assignee",
        "preferred_provider",
    ):
        if normalized.get(key) != task.get(key):
            patch[key] = normalized.get(key)
    patch["admission_repair_reason"] = "coordination_hygiene_email_ops_hijack"
    patch["cleanup_bucket"] = "admission_repaired"
    patch["coordination_bucket"] = "admission_repaired"
    patch["claim_error"] = ""
    patch["consecutive_claim_failures"] = 0
    patch["claim_backoff_until"] = None
    patch["dev_swarm_retry_requested"] = True
    return patch


def _agentic_hygiene_hijack_patch(task: dict[str, Any]) -> dict[str, Any] | None:
    """Undo coordination_backlog_hygiene forcing device_fabric on IDE/agentic lanes."""
    lane = str(task.get("execution_lane") or "").strip().lower()
    if lane not in _AGENTIC_PROTECTED_LANES:
        return None
    payload = dict(task.get("payload") or {})
    tclass = str(task.get("task_class") or "").lower()
    policy = str(task.get("execution_policy") or "").lower()
    hijacked = task.get("cleanup_bucket") == "needs_device_fabric_lane" or task.get(
        "coordination_bucket"
    ) == "needs_device_fabric_lane"
    if not hijacked:
        hijacked = policy == "read_only" and tclass == "operational" and (
            payload.get("studio_coding") is True
            or payload.get("execution_profile") == "coding"
            or bool(str(task.get("repo") or "").strip())
        )
    if not hijacked:
        return None
    from inneros_core_runtime import ops_dispatch_policy as odp

    doc = dict(task)
    if tclass == "operational" and (
        payload.get("studio_coding") is True or payload.get("execution_profile") == "coding"
    ):
        doc["task_class"] = "coding"
    if policy == "read_only":
        doc["execution_policy"] = "local_first"
    normalized = odp.apply_dispatch_policy(doc)
    patch: dict[str, Any] = {}
    for key in (
        "task_class",
        "execution_policy",
        "execution_lane",
        "runtime_profile",
        "preferred_model",
        "effective_model",
        "do_not_auto_dispatch",
        "payload",
        "admission_normalized",
        "dispatch_policy_revision",
    ):
        if normalized.get(key) != task.get(key):
            patch[key] = normalized.get(key)
    if not patch:
        patch["task_class"] = normalized.get("task_class") or "coding"
        patch["execution_policy"] = normalized.get("execution_policy") or "local_first"
    patch["admission_repair_reason"] = "coordination_hygiene_agentic_hijack"
    patch["cleanup_bucket"] = "admission_repaired"
    patch["coordination_bucket"] = "admission_repaired"
    patch["claim_error"] = ""
    patch["consecutive_claim_failures"] = 0
    patch["claim_backoff_until"] = None
    return patch


def coordination_backlog_repair_bucket(task: dict[str, Any]) -> str | None:
    """Hygiene bucket for admission repair — not every repair is device fabric."""
    repair = repair_misclassified_task(task)
    if not repair:
        return None
    reason = str(repair.get("admission_repair_reason") or "")
    target_lane = str(repair.get("execution_lane") or "").lower()
    lane = str(task.get("execution_lane") or "").strip().lower()
    if target_lane == "device_fabric" or reason == "device_fabric_read_misclassified_as_coding_without_repo":
        return "needs_device_fabric_lane"
    if lane in _AGENTIC_PROTECTED_LANES:
        return "needs_admission_repair"
    if looks_like_device_fabric_read(task):
        return "needs_device_fabric_lane"
    return "needs_admission_repair"


def _repair_false_platform_repo_slug(task: dict[str, Any]) -> dict[str, Any] | None:
    repo = str(task.get("repo") or "").strip()
    slug = repo.rsplit("/", 1)[-1].lower() if repo else ""
    if slug not in {"inneros-coordination"}:
        return None
    return {
        "repo": "Rafa-Innerchispa/innerops-agentic-platform",
        "admission_repair_reason": "coordination_project_slug_maps_platform",
        "claim_error": "",
        "consecutive_claim_failures": 0,
        "claim_backoff_until": None,
    }


def _repair_email_ops_backlog_false_positive(task: dict[str, Any]) -> dict[str, Any] | None:
    bucket = str(task.get("coordination_bucket") or task.get("cleanup_bucket") or "")
    if bucket != "email_ops_backlog":
        return None
    haystack = _haystack(task)
    checklist = " ".join(str(item) for item in task.get("checklist") or [])
    from inneros_core_runtime import ops_execution_class as oec

    if not oec.preserves_product_coding_despite_email_keywords(task, f"{haystack} {checklist}"):
        return None
    patch: dict[str, Any] = {
        "coordination_bucket": "admission_repaired",
        "cleanup_bucket": "admission_repaired",
        "task_class": "coding",
        "admission_repair_reason": "email_keyword_false_positive_product_coding",
        "dev_swarm_last_skip_reason": None,
        "dev_swarm_last_skip_at": None,
        "claim_error": "",
        "consecutive_claim_failures": 0,
        "claim_backoff_until": None,
    }
    assignee = str(task.get("assignee") or task.get("owner") or "").lower()
    if assignee == "dev_swarm":
        patch["execution_lane"] = "local_dev_swarm"
    return patch


def repair_misclassified_task(task: dict[str, Any]) -> dict[str, Any] | None:
    """Return Mongo $set patch when an existing task should be reclassified."""
    from inneros_core_runtime import ops_dispatch_policy as odp
    from inneros_core_runtime import ops_execution_class as oec

    slug_repair = _repair_false_platform_repo_slug(task)
    if slug_repair:
        return slug_repair
    if str(task.get("execution_lane") or "").strip().lower() == "agent_ops":
        email_hijack = _email_ops_backlog_hijack_patch(task)
        if email_hijack:
            return email_hijack
        email_repair = _repair_email_ops_backlog_false_positive(task)
        if email_repair:
            return email_repair
    else:
        email_repair = _repair_email_ops_backlog_false_positive(task)
        if email_repair:
            return email_repair
        email_hijack = _email_ops_backlog_hijack_patch(task)
        if email_hijack:
            return email_hijack

    hijack = _agentic_hygiene_hijack_patch(task)
    if hijack:
        return hijack

    payload = dict(task.get("payload") or {})
    adm = str(task.get("admission_normalized") or "")
    if oec.is_explicit_coding_task(task) and (
        payload.get("execution_profile") == "delivery_media"
        or payload.get("bounded_verify_policy") == "skip_generic_pytest"
        or adm.startswith("delivery_media")
    ):
        prov = str(task.get("assignee") or task.get("preferred_provider") or "cursor").lower()
        payload["execution_profile"] = "coding"
        payload["bounded_verify_policy"] = "pytest"
        payload.pop("verify_skip_reason", None)
        return {
            "payload": payload,
            "admission_normalized": f"agentic_coding_repair_{prov}",
            "admission_repair_reason": "delivery_media_keyword_false_positive",
            "claim_error": "",
            "consecutive_claim_failures": 0,
            "claim_backoff_until": None,
        }

    if task.get("admission_normalized") == "home_runtime_ops_no_repo" and oec.is_agentic_spend_task(task):
        if oec.is_home_assistant_control(task) and not str(task.get("repo") or "").strip():
            return None
        payload = dict(task.get("payload") or {})
        payload["repo_optional"] = True
        payload["worktree_required"] = False
        if oec.is_queue_e2e_canary(task):
            payload["execution_profile"] = "queue_e2e_canary"
        patch: dict[str, Any] = {
            "task_class": "verification" if oec.is_queue_e2e_canary(task) else "coding",
            "execution_lane": str(task.get("execution_lane") or "antigravity_interactive"),
            "payload": payload,
            "admission_normalized": "queue_e2e_canary_repair" if oec.is_queue_e2e_canary(task) else "agentic_spend_repair",
            "admission_repair_reason": "home_runtime_misclassified_agentic_spend",
            "claim_error": "",
            "consecutive_claim_failures": 0,
            "claim_backoff_until": None,
        }
        return patch
    if looks_like_github_capability_ops(task):
        payload = dict(task.get("payload") or {})
        if payload.get("repo_optional") is True and payload.get("worktree_required") is False:
            return None
        patched = _apply_no_worktree_capability(
            dict(task),
            reason="github_capability_no_worktree_repair",
            capability_plane="github_mcp",
            keep_agentic_lane=True,
        )
        patch: dict[str, Any] = {
            "payload": patched.get("payload"),
            "runtime_profile": patched.get("runtime_profile"),
            "admission_normalized": patched.get("admission_normalized"),
            "admission_repair_reason": "github_capability_no_worktree",
        }
        if patched.get("repo"):
            patch["repo"] = patched["repo"]
        else:
            patch["repo"] = None
        patch["claim_error"] = ""
        patch["claim_error_detail"] = None
        patch["consecutive_claim_failures"] = 0
        patch["claim_backoff_until"] = None
        return patch
    if str(task.get("execution_lane") or "").strip().lower() in _AGENTIC_PROTECTED_LANES:
        return odp.repair_dispatch_patch(task)
    if not looks_like_device_fabric_read(task):
        return odp.repair_dispatch_patch(task)
    lane = str(task.get("execution_lane") or "").lower()
    task_class = str(task.get("task_class") or "").lower()
    repo = str(task.get("repo") or task.get("related_project") or "").strip()
    if lane == "device_fabric" and task_class in {"operational", "business_ops"}:
        return None
    if task_class == "coding" and not repo:
        return {
            "task_class": "operational",
            "execution_lane": "device_fabric",
            "runtime_profile": "capability_read",
            "execution_policy": "read_only",
            "do_not_auto_dispatch": True,
            "admission_repair_reason": "device_fabric_read_misclassified_as_coding_without_repo",
        }
    return odp.repair_dispatch_patch(task)
