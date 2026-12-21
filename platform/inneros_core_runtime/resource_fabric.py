"""Global Resource Fabric registry for InnerOS.

Projects request capabilities. The fabric decides whether local Intel, local AMD,
cloud burst, or another provider should satisfy the task.
"""

from __future__ import annotations
from inneros_core_runtime import openai_responses_provider, vultr_cloud_provider, vultr_inference_provider

from datetime import datetime, timezone
from time import perf_counter
from typing import Any

from raphiia_openai import funding_registry, mongo_store
from raphiia_openai import digitalocean_amd_provider
from raphiia_openai import gemini_runtime
from raphiia_openai import local_discord_plane
from raphiia_openai import local_gitlab_plane
from raphiia_openai import assemblyai_provider
from raphiia_openai import boson_provider
from raphiia_openai import meta_model_provider
from raphiia_openai import provider_onboarding_plane

COL_PROVIDERS = "inneros_resource_providers"
COL_MODEL_REGISTRY = "inneros_model_registry"
COL_RESOURCE_LINKS = "inneros_resource_project_links"

_GENERIC_PROVIDER_CAPABILITIES = {"status", "preflight", "dry_run", "audit"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _manifest_provider_kind(manifest: dict[str, Any]) -> str:
    category = str(manifest.get("secret_category") or "").strip().lower()
    if category == "voice_ai_provider":
        return "external_voice_provider"
    return "external_provider"


def _registered_manifest_provider_documents(existing_ids: set[str] | None = None) -> list[dict[str, Any]]:
    """Project validated Provider Onboarding manifests into Resource Fabric docs.

    Native providers can carry richer runtime-specific metadata and therefore win
    on duplicate IDs. Generic manifest projection intentionally contains no raw
    credential values or invented endpoint health claims.
    """

    existing = {str(item).strip() for item in (existing_ids or set()) if str(item).strip()}
    result = provider_onboarding_plane.provider_list_manifests()
    if not result.get("ok"):
        return []

    projected: list[dict[str, Any]] = []
    for manifest in result.get("manifests") or []:
        provider_id = str(manifest.get("id") or "").strip()
        if not provider_id or provider_id in existing:
            continue
        preflight = provider_onboarding_plane.provider_preflight(provider_id)
        if not preflight.get("ok"):
            continue
        capabilities = [
            str(capability)
            for capability in manifest.get("capabilities") or []
            if str(capability).strip() and str(capability) not in _GENERIC_PROVIDER_CAPABILITIES
        ]
        projected.append(
            {
                "provider_id": provider_id,
                "label": str(manifest.get("label") or provider_id),
                "kind": _manifest_provider_kind(manifest),
                "capabilities": capabilities,
                "auth_mode": str(manifest.get("auth_mode") or "none"),
                "secret_category": str(manifest.get("secret_category") or ""),
                "risk_level": str(manifest.get("risk_level") or "read_only"),
                "local_first": False,
                "status": "configured",
                "cost_policy": "external_specialized_explicit_or_policy_routed",
                "governance": "Provider Onboarding manifest; server-side credentials; consuming workflow owns approval/evidence gates",
                "manifest_registered_at": manifest.get("registered_at"),
            }
        )
    projected.sort(key=lambda item: item["provider_id"])
    return projected


def bootstrap_global_resource_fabric(dry_run: bool = False) -> dict[str, Any]:
    providers = [
        {
            "provider_id": "local-amd-5",
            "label": "Local AMD .5",
            "kind": "local_node",
            "capabilities": ["coding", "heavy_reasoning", "gpu_inference", "tests_build"],
            "node": "192.168.1.5",
            "local_first": True,
            "status": "active",
        },
        {
            "provider_id": "local-intel-4",
            "label": "Local Intel .4",
            "kind": "local_node",
            "capabilities": ["coding", "tests_build", "browser_review", "fallback"],
            "node": "192.168.1.4",
            "local_first": True,
            "status": "active",
        },
        gemini_runtime.resource_provider_document(),
        digitalocean_amd_provider.resource_provider_document(),
        vultr_cloud_provider.resource_provider_document(),
        vultr_inference_provider.resource_provider_document(),
        local_gitlab_plane.resource_provider_document(),
        local_discord_plane.resource_provider_document(),
        assemblyai_provider.resource_provider_document(),
        boson_provider.resource_provider_document(),
        meta_model_provider.resource_provider_document(),
        {
            "provider_id": "openai-responses-api",
            "label": "OpenAI Responses API (Owner Vault)",
            "kind": "cloud_model_provider",
            "capabilities": ["design_premium", "visual_review", "complex_programming", "cloud_reasoning"],
            "local_first": False,
            "status": "active" if openai_responses_provider.resolve_openai_api_key() else "configured_needs_credential",
            "cost_policy": "explicit_escalation_only",
            "auth_mode": "owner_vault_api_key",
            "secret_category": "openai",
            "governance": "No Codex; cumulative USD + daily call limits enforced atomically; Qwen AMD first.",
        },
    ]
    provider_ids = {str(row.get("provider_id") or "") for row in providers}
    providers.extend(_registered_manifest_provider_documents(provider_ids))
    models = [
        {
            "model_provider": "local-amd",
            "provider_id": "local-amd-5",
            "task_classes": ["coding", "heavy_reasoning"],
            "priority": 10,
            "cost_policy": "local_first",
        },
        {
            "model_provider": "local-intel",
            "provider_id": "local-intel-4",
            "task_classes": ["tests_build", "browser_review", "fallback"],
            "priority": 20,
            "cost_policy": "local_first",
        },
        gemini_runtime.model_provider_document(),
        digitalocean_amd_provider.model_provider_document(),
        meta_model_provider.model_provider_document(),
        vultr_inference_provider.model_provider_document(),
        local_gitlab_plane.model_provider_document(),
        {
            "model_provider": "openai-responses-escalation",
            "provider_id": "openai-responses-api",
            "task_classes": ["design_premium", "visual_review", "complex_programming"],
            "priority": 35,
            "cost_policy": "explicit_escalation_only",
        },
    ]
    if dry_run:
        return {"ok": True, "dry_run": True, "providers": providers, "models": models, "funding": funding_registry.get_funding_registry_summary(limit=5)}
    db = mongo_store.get_db()
    now = _now()
    for doc in providers:
        doc = {**doc, "updated_at": now, "registry_version": "resource_fabric_v1"}
        db[COL_PROVIDERS].update_one({"provider_id": doc["provider_id"]}, {"$set": doc, "$setOnInsert": {"created_at": now}}, upsert=True)
    for doc in models:
        doc = {**doc, "updated_at": now, "registry_version": "model_registry_v1"}
        db[COL_MODEL_REGISTRY].update_one({"model_provider": doc["model_provider"]}, {"$set": doc, "$setOnInsert": {"created_at": now}}, upsert=True)
    return {"ok": True, "providers_count": len(providers), "models_count": len(models), "providers": providers, "models": models}


def resource_fabric_status(limit: int = 20) -> dict[str, Any]:
    db = mongo_store.get_db()
    return {
        "ok": True,
        "providers": list(db[COL_PROVIDERS].find({}, {"_id": 0}).sort("provider_id", 1).limit(limit)),
        "models": list(db[COL_MODEL_REGISTRY].find({}, {"_id": 0}).sort("priority", 1).limit(limit)),
        "links": list(db[COL_RESOURCE_LINKS].find({}, {"_id": 0}).sort("updated_at", -1).limit(limit)),
        "funding": funding_registry.get_funding_registry_summary(limit=5),
        "routing_policy": "local-first; cloud burst only when explicit capability/policy and approval gates are satisfied",
    }


def link_project_capability(project_id: str, capability: str, provider_id: str = "", task_id: str = "", dry_run: bool = False) -> dict[str, Any]:
    project = (project_id or "").strip()
    cap = (capability or "").strip()
    provider = (provider_id or "").strip()
    if not project or not cap:
        return {"ok": False, "error": "project_id_and_capability_required"}
    doc = {
        "project_id": project,
        "capability": cap,
        "provider_id": provider,
        "task_id": (task_id or "").strip(),
        "link_type": "capability_request",
        "updated_at": _now(),
    }
    if dry_run:
        return {"ok": True, "dry_run": True, "link": doc}
    mongo_store.get_db()[COL_RESOURCE_LINKS].update_one(
        {"project_id": project, "capability": cap, "provider_id": provider, "task_id": doc["task_id"]},
        {"$set": doc, "$setOnInsert": {"created_at": doc["updated_at"]}},
        upsert=True,
    )
    return {"ok": True, "link": doc}


def route_resource_request(
    project_id: str,
    task_class: str,
    prefer_cloud: bool = False,
    correlation_id: str = "",
    tenant_id: str = "",
    workflow_id: str = "",
    emit_audit: bool = True,
) -> dict[str, Any]:
    started = perf_counter()
    db = mongo_store.get_db()
    models = list(db[COL_MODEL_REGISTRY].find({"task_classes": task_class}, {"_id": 0}).sort("priority", 1))
    if not models:
        bootstrap_global_resource_fabric(dry_run=False)
        models = list(db[COL_MODEL_REGISTRY].find({"task_classes": task_class}, {"_id": 0}).sort("priority", 1))
    candidates = []
    for model in models:
        if not prefer_cloud and model.get("cost_policy") == "explicit_burst_only":
            continue
        provider = db[COL_PROVIDERS].find_one({"provider_id": model.get("provider_id")}, {"_id": 0}) or {}
        candidates.append({"model": model, "provider": provider, "selection_kind": "model"})

    # Non-model capabilities (voice, messaging, browser, tools, etc.) are first-class
    # Resource Fabric resources too. Fall back to provider capabilities when no
    # model registry entry exists for the requested task class.
    if not candidates:
        links = list(
            db[COL_RESOURCE_LINKS].find(
                {"project_id": project_id, "capability": task_class}, {"_id": 0}
            ).sort("updated_at", -1)
        )
        linked_ids = [str(row.get("provider_id") or "") for row in links if row.get("provider_id")]
        providers = list(
            db[COL_PROVIDERS].find(
                {"capabilities": task_class, "status": {"$in": ["active", "configured"]}}, {"_id": 0}
            )
        )
        for provider in providers:
            candidates.append(
                {
                    "model": None,
                    "provider": provider,
                    "selection_kind": "capability",
                    "explicit_project_link": provider.get("provider_id") in linked_ids,
                }
            )
        candidates.sort(
            key=lambda row: (
                0 if row.get("explicit_project_link") else 1,
                0 if (bool((row.get("provider") or {}).get("local_first")) != bool(prefer_cloud)) else 1,
                str((row.get("provider") or {}).get("provider_id") or ""),
            )
        )
    elif prefer_cloud:
        candidates.sort(key=lambda row: 0 if (row.get("model") or {}).get("cost_policy") == "explicit_burst_only" else 1)
    selected = candidates[0] if candidates else None
    result = {"ok": bool(selected), "project_id": project_id, "task_class": task_class, "selected": selected, "candidates": candidates}
    if emit_audit:
        try:
            from raphiia_openai import audit_fabric

            result["audit"] = audit_fabric.emit_route_decision(
                result,
                correlation_id=correlation_id,
                tenant_id=tenant_id,
                workflow_id=workflow_id,
                latency_ms=round((perf_counter() - started) * 1000, 3),
            )
        except Exception as exc:
            result["audit"] = {"ok": False, "error": type(exc).__name__, "message": str(exc)[:300]}
    return result


def get_central_resource_overview() -> dict[str, Any]:
    """Unified central resource manager view across Qwen AMD, OpenAI Responses, Gemini, and Vertex."""
    openai_budget = openai_responses_provider.get_budget_status()
    openai_models = [
        m["id"] for m in openai_responses_provider.list_authorized_models() if m["provider"] == "openai_responses_api"
    ]
    openai_auth = bool(openai_responses_provider.resolve_openai_api_key())
    rows = [
        {
            "provider": "local-amd-5 (Qwen AMD)",
            "account_and_project": "ralfiia-amd / 192.168.1.5 (vLLM :18000)",
            "available_models": [openai_responses_provider.DEFAULT_QWEN_MODEL],
            "balance_or_quota": "Local GPU (32 GB VRAM, $0/token)",
            "expiry": "N/A (local hardware)",
            "cumulative_usage": "$0.00 USD",
            "limits": "Local-first default; no external spend",
            "auth_status": "active_local",
            "last_real_test": "2026-12-11T23:18:58Z (studio.web_generate.v1, 10027.3 ms, $0)",
            "local_first": True,
        },
        {
            "provider": "openai-responses-api",
            "account_and_project": "Corporate Org (Owner Vault category=openai, key=api_key)",
            "available_models": openai_models,
            "balance_or_quota": f"${openai_budget['remaining_usd']:.4f} / ${openai_budget['max_usd']:.2f} USD cap",
            "expiry": "Org corporate credits (check platform.openai.com)",
            "cumulative_usage": f"${openai_budget['cumulative_usd']:.6f} USD ({openai_budget['calls_today']} calls today)",
            "limits": f"${openai_budget['max_usd']:.2f} USD max / {openai_budget['max_calls_per_day']} calls/day (atomic)",
            "auth_status": "authenticated_owner_vault" if openai_auth else "missing_credential",
            "last_real_test": "2026-12-11 (gpt-4.1-mini & gpt-6-luna Responses API PASS)",
            "local_first": False,
        },
        {
            "provider": "google-ai-platform (Gemini Developer API)",
            "account_and_project": "pcdoctorgye@gmail.com / AI Studio (.env GEMINI_API_KEY)",
            "available_models": ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-embedding-001"],
            "balance_or_quota": "AI Studio tier (check aistudio.google.com)",
            "expiry": "N/A (API key quota)",
            "cumulative_usage": "Read-only / explicit cloud lane only",
            "limits": "explicit_cloud_lane_only (no silent fallback)",
            "auth_status": "verified_models_list_http_200",
            "last_real_test": "2026-12-11 (GET /v1beta/models HTTP 200)",
            "local_first": False,
        },
        {
            "provider": "google-gemini-vertex (Vertex AI / GCP)",
            "account_and_project": "pcdoctorgye@gmail.com / innerops-agentic-platform (us-central1)",
            "available_models": ["gemini-2.5-flash", "gemini-2.5-flash-lite"],
            "balance_or_quota": "GCP Billing API disabled; check Console Credits",
            "expiry": "Check console.cloud.google.com/billing/credits",
            "cumulative_usage": "0 (no live Vertex inference executed)",
            "limits": "explicit_cloud_lane_only; apply_enabled=false",
            "auth_status": "gcloud_configured_adc_present",
            "last_real_test": "2026-12-11 (gcloud projects list: 10 active projects)",
            "local_first": False,
        },
    ]
    return {
        "ok": True,
        "generated_at": _now(),
        "routing_policy": "local-first (Qwen AMD priority 10); external providers explicit/authorized only",
        "resources": rows,
    }
