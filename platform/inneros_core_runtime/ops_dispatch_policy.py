"""Single dispatch brain: local-first, studio coding vs render, host deploy handoff."""

from __future__ import annotations

import os
import re
from typing import Any

_LOCAL_CLOUD_DENY_MARKERS = (
    "allow_cloud_inference",
    "solo modelos locales",
    "solo infraestructura local",
    "cero créditos",
    "zero external",
    "no asignar modelo",
    "no paid external",
    "sin créditos externos",
    "local only inference",
    "usar solo infraestructura",
)

_STUDIO_CODING_MARKERS = (
    "qwen",
    "vllm",
    "mcp ",
    "mcp-",
    "chatgpt web",
    "web studio",
    "conector web",
    "conector compacto",
    "inneros web",
    "studio chatgpt",
    "modelcontextprotocol",
    "amd gpu",
    "en amd",
    "nodo amd",
    "/api/chat",
    "inferencia local",
)

_HOST_DEPLOY_MARKERS = (
    "inneros-local-studio.service",
    "despliegue del servicio",
    "deployment procedures",
    "procedimientos de despliegue",
    "promover en intel",
    "publicar la compilación",
    "publicar compilación",
    "studio-promote",
    "release de inneros-local",
    "smoke test",
    "ya compilado",
)

_RENDER_MARKERS = (
    "mp4",
    "render_episode",
    "innerspark",
    "ffmpeg",
    "xtts",
    "wan 2",
    "comfyui",
    "episode_render",
    "studio_render",
)


def _haystack(task: dict[str, Any]) -> str:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    parts = [
        str(task.get("title") or ""),
        str(task.get("objective") or ""),
        str(task.get("correlation_id") or ""),
        str(task.get("human_task_id") or ""),
        str(payload.get("intent") or ""),
        str(payload.get("scope") or ""),
    ]
    return " ".join(parts).lower()


def task_assignee(task: dict[str, Any]) -> str:
    return str(
        task.get("assignee") or task.get("assigned_to") or task.get("preferred_provider") or ""
    ).strip().lower()


def ide_headless_automation_requested(task: dict[str, Any], provider: str | None = None) -> bool:
    """Owner opted into paid IDE headless for the authoritative assignee (any registered IDE agent)."""
    prov = (provider or task_assignee(task)).strip().lower()
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("ide_headless_automation") is True or payload.get("headless_automation") is True:
        return True
    if prov and payload.get(f"{prov}_headless_automation") is True:
        return True
    mode = str(payload.get("execution_mode") or "").strip().lower()
    if prov and mode in {f"{prov}_headless", f"headless_{prov}"}:
        return True
    # Legacy Cursor-only flags
    if prov == "cursor":
        if payload.get("cursor_headless_automation") is True:
            return True
        if mode in {"cursor_headless", "headless_cursor"}:
            return True
    return False


def cursor_headless_automation_requested(task: dict[str, Any]) -> bool:
    return ide_headless_automation_requested(task, "cursor")


def assignee_allows_paid_ide_spend(task: dict[str, Any]) -> bool:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("allow_paid_external") is True:
        return True
    if payload.get("allow_cloud_inference") is True:
        return True
    prov = task_assignee(task)
    if prov and payload.get(f"allow_{prov}_cloud_spend") is True:
        return True
    if prov == "cursor" and payload.get("allow_cursor_composer_spend") is True:
        return True
    return ide_headless_automation_requested(task, prov)


def _payload_bool(task: dict[str, Any], key: str) -> bool | None:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if key not in payload and key not in task:
        return None
    raw = payload.get(key, task.get(key))
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return None
    s = str(raw).strip().lower()
    return s in {"1", "true", "yes", "on"}


def task_forbids_paid_cloud(task: dict[str, Any]) -> bool:
    """Owner intent: no external IDE/cloud inference spend."""
    if _payload_bool(task, "allow_cloud_inference") is False:
        return True
    if _payload_bool(task, "allow_paid_external") is False:
        return True
    if _payload_bool(task, "local_inference_only") is True:
        return True
    if _payload_bool(task, "external_models_allowed") is False:
        return True
    if _payload_bool(task, "no_paid_external_spend") is True:
        return True
    if _payload_bool(task, "no_external_spend") is True:
        return True
    if _payload_bool(task, "no_paid_spend") is True:
        return True
    policy = str(task.get("execution_policy") or "").strip().lower()
    if policy in {"local_first", "local-only", "local_only"}:
        payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
        if payload.get("allow_cloud_inference") is False:
            return True
    text = _haystack(task)
    return any(m in text for m in _LOCAL_CLOUD_DENY_MARKERS[1:])


def local_ops_model_label(provider: str) -> str:
    prov = (provider or "").strip().lower()
    env_key = f"INNEROS_{prov.upper().replace('-', '_')}_LOCAL_OPS_MODEL"
    return (
        os.getenv(env_key, "").strip()
        or os.getenv("INNEROS_LOCAL_IDE_OPS_MODEL", "").strip()
        or "local-first-handoff"
    )


def _looks_like_paid_cloud_model(model: str) -> bool:
    m = (model or "").strip().lower()
    if not m:
        return False
    if m.startswith("local") or "handoff" in m:
        return False
    return any(x in m for x in ("gemini", "gpt", "composer", "claude", "sonnet", "opus"))


def resolve_preferred_model(task: dict[str, Any], provider: str) -> str:
    pinned = str(task.get("preferred_model") or task.get("effective_model") or "").strip()
    if task_forbids_paid_cloud(task):
        if pinned and not _looks_like_paid_cloud_model(pinned):
            return pinned
        return local_ops_model_label(provider)
    if pinned:
        return pinned
    from inneros_core_runtime import interactive_ops_runner as ior

    return ior.pinned_model(provider)


def is_host_service_deploy_task(task: dict[str, Any]) -> bool:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if str(payload.get("task_kind") or task.get("task_kind") or "").lower() in {
        "host_service_deploy",
        "host_deploy",
        "service_promote",
    }:
        return True
    if payload.get("host_service_deploy") is True:
        return True
    text = _haystack(task)
    if not any(m in text for m in _HOST_DEPLOY_MARKERS):
        return False
    # Pure promote/deploy without a coding objective.
    if any(m in text for m in ("implement", "refactor", "pull request", "abrir pr", "parche")):
        if not any(m in text for m in _HOST_DEPLOY_MARKERS):
            return False
    return True


def is_studio_product_coding_task(task: dict[str, Any]) -> bool:
    repo = str(task.get("repo") or "").lower()
    if "inneros-local-studio" not in repo and "inneros-local-studio" not in _haystack(task):
        return False
    if is_host_service_deploy_task(task):
        return False
    text = _haystack(task)
    if any(m in text for m in _STUDIO_CODING_MARKERS):
        return True
    tclass = str(task.get("task_class") or "").lower()
    if tclass in {"coding", "implementation"} and not any(m in text for m in _RENDER_MARKERS):
        return True
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("studio_coding") is True:
        return True
    return False


def studio_autonomous_after_owner_auth(task: dict[str, Any]) -> bool:
    """Studio factory OPS: owner auth enables headless bounded completion (not chat-only)."""
    from inneros_core_runtime import ops_queue_reliability as oqr

    from inneros_core_runtime import agent_provider_registry as apr
    from inneros_core_runtime.ops_headless_execution_policy import PAID_HEADLESS_PROVIDERS

    provider = task_assignee(task)
    lane = str(task.get("execution_lane") or "").lower()
    if ide_headless_automation_requested(task, provider):
        return oqr.owner_dispatch_eligible(task)
    if provider in PAID_HEADLESS_PROVIDERS and task_forbids_paid_cloud(task):
        return False
    if provider in apr.interactive_providers() and "interactive" in lane and task_forbids_paid_cloud(task):
        return False

    if not oqr.owner_dispatch_eligible(task):
        return False
    repo = str(task.get("repo") or "").lower()
    worktree = str(task.get("worktree") or task.get("local_worktree") or "").strip()
    tclass = str(task.get("task_class") or "").lower()
    # CreatorCore / factory OPS may carry host_service_deploy stamps while still being coding work.
    if "inneros-local-studio" in repo and worktree and tclass in {"coding", "implementation"}:
        return True
    if not is_studio_product_coding_task(task):
        return False
    if worktree:
        return True
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    return str(payload.get("interaction_mode") or "").lower() == "autonomous"


def requires_ide_handoff_not_headless(task: dict[str, Any]) -> bool:
    """Antigravity/Cursor IDE session — never subscription bounded autopilot."""
    if studio_autonomous_after_owner_auth(task):
        return False
    if is_host_service_deploy_task(task):
        return True
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("interactive_handoff_only") is True:
        return True
    if payload.get("skip_antigravity_subscription_bounded") is True:
        return True
    mode = str(payload.get("interaction_mode") or "").strip().lower()
    if mode in {"ide_handoff", "owner_interactive", "interactive_only"}:
        return True
    return False


def infer_execution_node_override(task: dict[str, Any]) -> str | None:
    """AMD/Qwen studio coding should not stay on Intel when objective says AMD."""
    from inneros_core_runtime import ops_execution_node_routing as oenr

    if is_host_service_deploy_task(task):
        inferred = oenr.infer_execution_node_from_task(task)
        return inferred
    if not is_studio_product_coding_task(task):
        return None
    text = _haystack(task)
    if any(m in text for m in ("qwen", "vllm", " en amd", "nodo amd", "192.168.1.5", "gpu worker")):
        return "amd"
    return oenr.infer_execution_node_from_task(task)


def apply_dispatch_policy(task: dict[str, Any]) -> dict[str, Any]:
    """Normalize model, verify profile, and handoff flags before persist."""
    doc = dict(task)
    payload = dict(doc.get("payload") or {})
    provider = str(doc.get("preferred_provider") or doc.get("assignee") or "").strip().lower()

    if task_forbids_paid_cloud(doc):
        payload.setdefault("allow_cloud_inference", False)
        payload["local_inference_only"] = True
        payload.setdefault("no_external_spend", True)
        doc["execution_policy"] = doc.get("execution_policy") or "local_first"
        model = resolve_preferred_model(doc, provider)
        doc["preferred_model"] = model
        doc["effective_model"] = model
        tclass = str(doc.get("task_class") or "").lower()
        lane = str(doc.get("execution_lane") or "").lower()
        from inneros_core_runtime import agent_provider_registry as apr
        from inneros_core_runtime.ops_headless_execution_policy import PAID_HEADLESS_PROVIDERS

        _ide_agents = apr.interactive_providers() & PAID_HEADLESS_PROVIDERS
        if tclass in {"coding", "implementation", "development"} and provider in _ide_agents:
            if is_studio_product_coding_task(doc):
                if ide_headless_automation_requested(doc, provider):
                    payload["interaction_mode"] = "autonomous"
                    payload.setdefault(
                        "autonomy_policy",
                        {"headless_after_owner_auth": True, "verify": "bounded_executor"},
                    )
                    doc["do_not_auto_dispatch"] = False
                    payload["do_not_auto_dispatch"] = False
                    payload.pop("interactive_handoff_only", None)
                elif provider in _ide_agents and "interactive" in lane:
                    payload["interaction_mode"] = "ide_handoff"
                    payload["interactive_handoff_only"] = True
                    doc["do_not_auto_dispatch"] = True
                    payload["do_not_auto_dispatch"] = True
                    payload.pop("autonomy_policy", None)
                else:
                    payload.setdefault("interaction_mode", "autonomous")
                    payload.setdefault(
                        "autonomy_policy",
                        {"headless_after_owner_auth": True, "verify": "bounded_executor"},
                    )
            else:
                payload.setdefault("interactive_handoff_only", True)
                payload.setdefault("skip_antigravity_subscription_bounded", True)
                doc["do_not_auto_dispatch"] = doc.get("do_not_auto_dispatch", True)

    if is_host_service_deploy_task(doc):
        payload["host_service_deploy"] = True
        payload["task_kind"] = payload.get("task_kind") or "host_service_deploy"
        payload["skip_antigravity_subscription_bounded"] = True
        payload["interactive_handoff_only"] = True
        payload["requires_deploy_approval"] = payload.get("requires_deploy_approval", True)
        doc["task_kind"] = payload["task_kind"]
        doc["do_not_auto_dispatch"] = True
        payload["do_not_auto_dispatch"] = True
        doc["task_class"] = str(doc.get("task_class") or "operational").lower()
        doc["runtime_profile"] = doc.get("runtime_profile") or "capability_mutation_gated"
        doc["admission_normalized"] = doc.get("admission_normalized") or "host_service_deploy_handoff"

    if is_studio_product_coding_task(doc):
        payload["studio_coding"] = True
        payload["bounded_verify_policy"] = payload.get("bounded_verify_policy") or "python_tests_studio"
        payload.pop("studio_render", None)
        doc["runtime_profile"] = "python-tests"
        doc["admission_normalized"] = doc.get("admission_normalized") or "studio_product_coding"
        node = infer_execution_node_override(doc)
        if node in {"intel", "amd"}:
            payload["target_execution_node"] = node
            payload["execution_node"] = node
            payload["owner_execution_node"] = node
            doc["execution_node"] = node

    doc["payload"] = payload
    doc["dispatch_policy_revision"] = "20261216-assignee-v1"
    return doc


def _payload_dict(task: dict[str, Any]) -> dict[str, Any]:
    raw = task.get("payload")
    return dict(raw) if isinstance(raw, dict) else {}


def assignee_model_coherence_blockers(task: dict[str, Any]) -> list[dict[str, str]]:
    """Assignee is authoritative for every IDE agent; local_first cannot hide paid model pins."""
    from inneros_core_runtime import agent_provider_registry as apr

    assignee = task_assignee(task)
    if assignee not in apr.interactive_providers():
        return []
    if not task_forbids_paid_cloud(task):
        return []
    if assignee_allows_paid_ide_spend(task):
        return []
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    model = str(task.get("preferred_model") or task.get("effective_model") or "").strip()
    if model and _looks_like_paid_cloud_model(model):
        return [
            {
                "code": "local_first_conflicts_with_paid_model",
                "detail": (
                    f"assignee={assignee} with local_first/no_external_spend cannot pin {model}; "
                    "use local-first-handoff, set ide_headless_automation or "
                    f"{assignee}_headless_automation=true (explicit paid IDE spend), or "
                    f"allow_{assignee}_cloud_spend / allow_paid_external in payload."
                ),
            }
        ]
    if str(payload.get("interaction_mode") or "").lower() == "autonomous":
        return [
            {
                "code": "local_first_conflicts_with_autonomous_ide",
                "detail": (
                    f"local_first task assigned to {assignee} cannot use interaction_mode=autonomous "
                    "without ide_headless_automation or "
                    f"{assignee}_headless_automation=true."
                ),
            }
        ]
    return []


def assignee_execution_panorama(task: dict[str, Any]) -> dict[str, Any]:
    """Read-only contract summary so coordinators see how a task should complete (any IDE agent)."""
    from inneros_core_runtime import agent_provider_registry as apr
    from inneros_core_runtime.ops_headless_execution_policy import PAID_HEADLESS_PROVIDERS

    assignee = task_assignee(task)
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    local_first = task_forbids_paid_cloud(task)
    headless = ide_headless_automation_requested(task, assignee)
    blockers = assignee_model_coherence_blockers(task)
    return {
        "assignee": assignee,
        "assignee_authoritative": True,
        "registered_ide": assignee in apr.interactive_providers(),
        "paid_headless_capable": assignee in PAID_HEADLESS_PROVIDERS,
        "local_first": local_first,
        "ide_headless_automation": headless,
        "allows_paid_ide_spend": assignee_allows_paid_ide_spend(task),
        "requires_ide_handoff_not_headless": requires_ide_handoff_not_headless(task),
        "do_not_auto_dispatch": bool(task.get("do_not_auto_dispatch") or payload.get("do_not_auto_dispatch")),
        "interaction_mode": payload.get("interaction_mode"),
        "execution_lane": task.get("execution_lane"),
        "preferred_model": task.get("preferred_model"),
        "admission_blockers": blockers,
        "dispatch_policy_revision": task.get("dispatch_policy_revision"),
    }


def dispatch_repair_eligible(task: dict[str, Any]) -> bool:
    """Only repair live misroutes — never noop revision stamps on generic tasks."""
    model = str(task.get("preferred_model") or task.get("effective_model") or "")
    if task_forbids_paid_cloud(task) and _looks_like_paid_cloud_model(model):
        return True
    if is_host_service_deploy_task(task) and not _payload_dict(task).get("skip_antigravity_subscription_bounded"):
        return True
    if is_studio_product_coding_task(task):
        payload = _payload_dict(task)
        if payload.get("studio_coding") is not True or str(task.get("runtime_profile") or "") != "python-tests":
            return True
        if _looks_like_paid_cloud_model(model):
            return True
    return False


def repair_dispatch_patch(task: dict[str, Any]) -> dict[str, Any] | None:
    """Mongo $set for tasks created before dispatch policy."""
    if not dispatch_repair_eligible(task):
        return None
    fixed = apply_dispatch_policy(dict(task))
    before_payload = _payload_dict(task)
    after_payload = _payload_dict(fixed)
    patch: dict[str, Any] = {}
    for key in (
        "preferred_model",
        "effective_model",
        "execution_policy",
        "runtime_profile",
        "task_class",
        "task_kind",
        "do_not_auto_dispatch",
        "execution_node",
        "admission_normalized",
    ):
        if fixed.get(key) != task.get(key):
            patch[key] = fixed.get(key)
    if after_payload != before_payload:
        patch["payload"] = after_payload
    if not patch:
        return None
    patch["admission_repair_reason"] = "dispatch_policy_repair"
    patch["dispatch_policy_revision"] = fixed.get("dispatch_policy_revision")
    patch["claim_error"] = ""
    patch["consecutive_claim_failures"] = 0
    patch["claim_backoff_until"] = None
    return patch