"""Resolve ops task → real execution runner (fail-closed, no silent internal fallback)."""

from __future__ import annotations

from typing import Any

def _interactive_ide_providers() -> frozenset[str]:
    from inneros_core_runtime import agent_provider_registry as apr

    return apr.interactive_providers()


# Compat: usar agent_provider_registry.interactive_providers() en runtime
INTERACTIVE_IDE_PROVIDERS = frozenset({"cursor", "codex", "antigravity", "gemini", "chatgpt", "meta"})


def _ide_providers() -> frozenset[str]:
    try:
        return _interactive_ide_providers()
    except Exception:
        return INTERACTIVE_IDE_PROVIDERS


def _internal_providers() -> frozenset[str]:
    """Use the same normalized, extensible provider set as task admission."""
    from inneros_core_runtime import agent_provider_registry as apr

    return frozenset(normalize_provider(p) for p in apr.internal_providers())
INTERNAL_BOUNDED_RUNNER = "internal_bounded_local"
EMAIL_INTELLIGENCE_RUNNER = "email_intelligence_local"
INTERACTIVE_IDE_RUNNER = "interactive_ide_handoff"
CURSOR_INTERACTIVE_RUNNER = "cursor_interactive"
PEER_OPS_RUNNER = "peer_ops_a2a"
BLOCKED_RUNNER = "blocked"
DEVICE_FABRIC_RUNNER = "device_fabric_capability"
CAPABILITY_RUNTIME_RUNNER = "capability_runtime_local"
CURSOR_PINNED_MODEL = __import__("os").getenv("CURSOR_OPS_PINNED_MODEL", "composer-2.5-fast").strip()

# WhatsApp owner gate: only external IDE agents that spend cloud/IDE credits.
EXTERNAL_SPEND_IDE_PROVIDERS = frozenset({"cursor", "codex", "antigravity", "gemini"})


def requires_external_owner_authorization(envelope_dict: dict[str, Any], binding: dict[str, Any] | None = None) -> bool:
    """True when owner must CONFIRMAR before execution (Cursor/Codex/Antigravity/Gemini IDE lanes)."""
    from inneros_core_runtime import ops_dispatch_policy as odp

    env = merge_task_dispatch_fields(envelope_dict)
    if odp.task_forbids_paid_cloud(env):
        return False
    binding = binding or resolve_execution_binding(env)
    provider = str(binding.get("provider_normalized") or normalize_provider(env.get("preferred_provider") or env.get("assignee")))
    return provider in EXTERNAL_SPEND_IDE_PROVIDERS

_DISPATCH_KEYS = (
    "dispatch_mode",
    "do_not_auto_dispatch",
    "model_preflight_required",
    "automatic_model_fallback_allowed",
    "production_mutations_allowed",
    "contract_revision",
    "assignment_override",
    "source_message_id",
    "owner_approved",
    "owner_authorized_at",
    "requested_agent",
    "task_kind",
    "peer_action",
    "service_id",
    "node",
    "payload",
)


def normalize_provider(value: str | None) -> str:
    from inneros_core_runtime import agent_provider_registry as apr

    return apr.normalize_provider(value)


def merge_task_dispatch_fields(task: dict[str, Any]) -> dict[str, Any]:
    """Flatten nested payload dispatch controls onto the workflow envelope."""
    merged = dict(task or {})
    payload = dict(merged.get("payload") or {})
    if isinstance(merged.get("payload"), dict):
        for key in _DISPATCH_KEYS:
            if key == "payload":
                continue
            if key in payload and merged.get(key) in (None, "", {}):
                merged[key] = payload[key]
    if not merged.get("objective") and merged.get("body"):
        merged["objective"] = str(merged.get("body") or "")[:8000]
    if not merged.get("title") and merged.get("objective"):
        merged["title"] = str(merged["objective"])[:500]
    return merged


def _pinned_model(provider: str, env: dict[str, Any] | None = None) -> str:
    if env:
        from inneros_core_runtime import ops_dispatch_policy as odp

        return odp.resolve_preferred_model(env, provider)
    from inneros_core_runtime import interactive_ops_runner as ior

    return ior.pinned_model(provider)


# Claim starts as "claimed" then heartbeat/lease promote to in_progress.
_INTERACTIVE_CLAIM_STATUSES = frozenset({"claimed", "in_progress", "running", "verification"})


def _interactive_claim_active(env: dict[str, Any], provider: str) -> bool:
    if provider not in _ide_providers():
        return False
    status = str(env.get("status") or "").lower()
    return status in _INTERACTIVE_CLAIM_STATUSES and bool(str(env.get("claim_token") or "").strip())


def _cursor_claim_active(env: dict[str, Any], provider: str) -> bool:
    return provider == "cursor" and _interactive_claim_active(env, provider)


def _is_business_ops_email_envelope(env: dict[str, Any]) -> bool:
    task_class = str(env.get("task_class") or "").lower()
    lane = str(env.get("execution_lane") or "").lower()
    title = str(env.get("title") or "")
    return task_class == "business_ops" or lane in {"email_intelligence", "business_ops"} or title.startswith("[Correo/")


def resolve_execution_binding(envelope_dict: dict[str, Any]) -> dict[str, Any]:
    """Decide whether Temporal may run the internal bounded local path."""
    env = merge_task_dispatch_fields(envelope_dict)
    provider = normalize_provider(
        env.get("preferred_provider") or env.get("assignee") or env.get("assigned_to")
    )
    lane = str(env.get("execution_lane") or "").strip().lower()
    try:
        from inneros_core_runtime.ops_execution_coherence import coerce_lane_to_provider

        lane = coerce_lane_to_provider(provider, lane)
    except Exception:
        pass
    dispatch_mode = str(env.get("dispatch_mode") or "").strip().lower()
    do_not_auto = bool(env.get("do_not_auto_dispatch"))
    model_preflight = bool(env.get("model_preflight_required"))
    preferred_model = env.get("preferred_model")
    effective_model = env.get("effective_model") or preferred_model
    model_missing = preferred_model is None or str(preferred_model).strip() == ""

    base = {
        "provider_normalized": provider,
        "execution_lane": lane or None,
        "dispatch_mode": dispatch_mode or None,
        "do_not_auto_dispatch": do_not_auto,
        "model_preflight_required": model_preflight,
        "preferred_model": preferred_model,
    }

    if _interactive_claim_active(env, provider):
        expected_model = _pinned_model(provider, env)
        pinned_ok = str(effective_model or preferred_model or "").strip() == expected_model
        runner = CURSOR_INTERACTIVE_RUNNER if provider == "cursor" else INTERACTIVE_IDE_RUNNER
        if model_preflight and not pinned_ok:
            return {
                **base,
                "ok": False,
                "allowed": False,
                "runner": runner,
                "status": "blocked",
                "error": f"{provider}_model_not_accredited",
                "message": f"Modelo acreditado requerido: {expected_model}.",
            }
        complete_tool = f"{provider}_complete_ops_task"
        return {
            **base,
            "ok": True,
            "allowed": False,
            "runner": runner,
            "status": str(env.get("status") or "claimed"),
            "error": None,
            "interactive_execution": True,
            "message": (
                f"Claim {provider} activo: ejecución IDE; cierre con {complete_tool} + evidencia (Temporal gate)."
            ),
        }

    if model_preflight and model_missing:
        return {
            **base,
            "ok": False,
            "allowed": False,
            "runner": BLOCKED_RUNNER,
            "status": "waiting_for_model_binding",
            "error": "preferred_model_missing",
            "message": "model_preflight_required pero preferred_model no está fijado en el contrato.",
        }

    owner_approved = bool(env.get("owner_approved") or env.get("owner_authorized_at"))

    if _is_business_ops_email_envelope(env):
        return {
            **base,
            "ok": True,
            "allowed": True,
            "runner": EMAIL_INTELLIGENCE_RUNNER,
            "status": "ready",
            "error": None,
            "read_only": True,
            "requires_repo": False,
            "message": "business_ops/email_intelligence: ejecutor local de correo sin worktree Git.",
        }

    payload = env.get("payload") if isinstance(env.get("payload"), dict) else {}
    capability_plane = str(payload.get("capability_plane") or env.get("capability_plane") or "").strip().lower()
    if lane in {"device_fabric", "operational_device_fabric"} or capability_plane == "device_fabric":
        return {
            **base,
            "ok": True,
            "allowed": True,
            "runner": DEVICE_FABRIC_RUNNER,
            "status": "ready",
            "error": None,
            "read_only": True,
            "requires_repo": False,
            "message": "device_fabric read/capability plane (repo not required)",
        }

    if lane == "capability_runtime" or capability_plane == "capability_runtime":
        return {
            **base,
            "ok": True,
            "allowed": True,
            "runner": CAPABILITY_RUNTIME_RUNNER,
            "status": "ready",
            "error": None,
            "read_only": True,
            "requires_repo": False,
            "message": "capability_runtime operational plane (repo not required)",
        }

    task_kind = str(env.get("task_kind") or "").strip().lower()
    if lane == "peer_ops" or task_kind == "peer_ops":
        requested_agent = str(env.get("requested_agent") or "").strip().upper().replace("_", "-")
        peer_action = str(env.get("peer_action") or "").strip().lower()
        service_id = str(env.get("service_id") or "").strip().lower()
        node = str(env.get("node") or "").strip().lower()

        def blocked(error: str, message: str, status: str = "waiting_for_binding") -> dict[str, Any]:
            return {
                **base, "ok": False, "allowed": False,
                "runner": BLOCKED_RUNNER, "status": status,
                "error": error, "message": message,
            }

        if lane != "peer_ops" or task_kind != "peer_ops":
            return blocked("peer_ops_lane_mismatch", "peer_ops exige task_kind y execution_lane coincidentes.")
        if requested_agent != "AG-41":
            return blocked("peer_ops_target_invalid", "peer_ops requiere el ejecutor registrado AG-41.")
        if do_not_auto or dispatch_mode in {"owner_interactive_handoff", "interactive_handoff", "manual"}:
            return blocked("do_not_auto_dispatch", "peer_ops no puede ejecutar cuando auto-dispatch esta desactivado.")
        if not owner_approved:
            return blocked(
                "peer_ops_owner_approval_required",
                "peer_ops requiere autorizacion explicita del owner.",
                "waiting_for_owner_approval",
            )
        # The A2A runner historically returned a status snapshot for every
        # message. Do not interpret snapshot delivery as completing a host
        # mutation. Until a governed host approval and typed mutation executor
        # are independently certified, peer_ops admits status-only requests.
        if peer_action != "status":
            return blocked(
                "peer_ops_mutation_not_accredited",
                "peer_ops solo admite status de lectura; mutaciones requieren ejecutor host acreditado.",
            )
        if node not in {"amd", "primary", "intel"}:
            return blocked("peer_ops_node_not_allowlisted", "Nodo no autorizado para peer_ops.")
        if not service_id or len(service_id) > 64 or any(
            ch not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for ch in service_id
        ):
            return blocked("peer_ops_service_id_required", "Se requiere un service_id tipado y valido.")
        return {
            **base,
            "ok": True,
            "allowed": True,
            "runner": PEER_OPS_RUNNER,
            "status": "ready",
            "error": None,
            "target_agent": "AG-41",
            "peer_action": peer_action,
            "service_id": service_id,
            "node": node,
            "read_only": True,
            "message": "owner-authorized read-only peer_ops status routed to AG-41",
        }
    if provider == "codex" and (do_not_auto or dispatch_mode in {"owner_interactive_handoff", "interactive_handoff", "manual"}):
        codex_model = str(
            __import__("os").getenv("CODEX_OPS_PINNED_MODEL", __import__("os").getenv("CODEX_WHATSAPP_MODEL", "gpt-5.6-sol"))
        ).strip()
        return {
            **base,
            "ok": False,
            "allowed": False,
            "runner": INTERACTIVE_IDE_RUNNER,
            "status": "awaiting_codex_claim",
            "error": "codex_claim_required",
            "message": f"Temporal detenido. Usa codex_claim_ops_task (owner_approved); modelo {codex_model}.",
            "preferred_model_default": codex_model,
        }

    if provider == "cursor" and (do_not_auto or dispatch_mode in {"owner_interactive_handoff", "interactive_handoff", "manual"}):
        return {
            **base,
            "ok": False,
            "allowed": False,
            "runner": CURSOR_INTERACTIVE_RUNNER,
            "status": "awaiting_cursor_claim",
            "error": "cursor_claim_required",
            "message": (
                "Temporal detenido. Usa cursor_claim_ops_task (owner_approved) en sesión Cursor; "
                f"modelo fijado {CURSOR_PINNED_MODEL}."
            ),
            "preferred_model_default": CURSOR_PINNED_MODEL,
        }

    if provider in _ide_providers() - {"cursor", "codex"} and (
        do_not_auto or dispatch_mode in {"owner_interactive_handoff", "interactive_handoff", "manual"}
    ):
        pin = _pinned_model(provider, env)
        return {
            **base,
            "ok": False,
            "allowed": False,
            "runner": INTERACTIVE_IDE_RUNNER,
            "status": f"awaiting_{provider}_claim",
            "error": f"{provider}_claim_required",
            "message": (
                f"Temporal detenido. Usa {provider}_claim_ops_task o {provider}_owner_order "
                f"(owner_approved); modelo fijado {pin or 'env'}."
            ),
            "preferred_model_default": pin or None,
        }

    if do_not_auto or dispatch_mode in {"owner_interactive_handoff", "interactive_handoff", "manual"}:
        return {
            **base,
            "ok": False,
            "allowed": False,
            "runner": BLOCKED_RUNNER,
            "status": "waiting_for_binding",
            "error": "do_not_auto_dispatch",
            "message": (
                "Auto-dispatch bloqueado: requiere ejecutor interactivo (Cursor/owner). "
                "Temporal no debe usar el carril internal genérico."
            ),
        }

    if provider in _ide_providers():
        if lane in {"", "internal", "mcp"}:
            return {
                **base,
                "ok": False,
                "allowed": False,
                "runner": INTERACTIVE_IDE_RUNNER,
                "status": "waiting_for_binding",
                "error": "interactive_provider_requires_ide_runner",
                "message": (
                    f"preferred_provider={provider} no puede ejecutarse por carril internal/local genérico. "
                    "Use sesión IDE o runner explícito."
                ),
            }
        if provider == "cursor" and lane in {"interactive_ide", "owner_handoff", "cursor_session", "cursor_interactive", "external_ide"}:
            return {
                **base,
                "ok": False,
                "allowed": False,
                "runner": CURSOR_INTERACTIVE_RUNNER,
                "status": "awaiting_cursor_claim",
                "error": "cursor_claim_required",
                "message": f"Esperando cursor_claim_ops_task en sesión activa (modelo {CURSOR_PINNED_MODEL}).",
                "preferred_model_default": CURSOR_PINNED_MODEL,
            }
        if provider == "codex" and lane in {"interactive_ide", "codex_interactive", "owner_handoff", "external_ide"}:
            return {
                **base,
                "ok": False,
                "allowed": False,
                "runner": INTERACTIVE_IDE_RUNNER,
                "status": "awaiting_codex_claim",
                "error": "codex_claim_required",
                "message": "Esperando codex_claim_ops_task con owner_approved.",
            }
        ide_lane = f"{provider}_interactive"
        if provider in _ide_providers() - {"cursor", "codex"} and lane in {
            "interactive_ide",
            ide_lane,
            "owner_handoff",
            "external_ide",
        }:
            pin = _pinned_model(provider, env)
            return {
                **base,
                "ok": False,
                "allowed": False,
                "runner": INTERACTIVE_IDE_RUNNER,
                "status": f"awaiting_{provider}_claim",
                "error": f"{provider}_claim_required",
                "message": f"Esperando {provider}_claim_ops_task con owner_approved (modelo {pin or 'env'}).",
                "preferred_model_default": pin or None,
            }
        if lane in {"interactive_ide", "owner_handoff", "cursor_session", "external_ide"}:
            return {
                **base,
                "ok": False,
                "allowed": False,
                "runner": INTERACTIVE_IDE_RUNNER,
                "status": "waiting_for_binding",
                "error": "interactive_handoff_pending",
                "message": f"Esperando claim/ejecución en sesión {provider}.",
            }

    if lane in {"internal", "local_dev_swarm", "dev_swarm"} or provider in _internal_providers():
        # The internal bounded runner creates a governed Git worktree. Without
        # a real owner/repo it cannot execute an infrastructure request, even
        # when a local model generates convincing instructions.
        repo_ref = str(env.get("repo") or env.get("related_project") or "").strip()
        valid_repo_ref = (
            len(repo_ref.split("/")) == 2
            and all(part and not part.startswith(".") for part in repo_ref.split("/"))
            and all(c.isalnum() or c in "._-/" for c in repo_ref)
        )
        if not valid_repo_ref and lane != "canary":
            return {
                **base,
                "ok": False,
                "allowed": False,
                "runner": BLOCKED_RUNNER,
                "status": "waiting_for_binding",
                "error": "bounded_runner_requires_repo",
                "message": (
                    "No hay repositorio owner/repo registrado para el ejecutor "
                    "interno. Una tarea de operaciones de host requiere un "
                    "ejecutor autorizado y evidencia real; no se simulara "
                    "un worktree ni se aceptara una respuesta del modelo."
                ),
            }
        return {
            **base,
            "ok": True,
            "allowed": True,
            "runner": INTERNAL_BOUNDED_RUNNER,
            "status": "ready",
            "error": None,
            "message": "internal_bounded_local permitted",
        }

    return {
        **base,
        "ok": False,
        "allowed": False,
        "runner": BLOCKED_RUNNER,
        "status": "waiting_for_binding",
        "error": "execution_binding_unresolved",
        "message": f"No hay runner confirmado para provider={provider} lane={lane or 'unset'}.",
    }


def _claim_error_es(provider: str) -> str:
    return (
        f"Requiere sesión {provider} activa y autorización owner (claim); no se usa runner interno."
    )


INTERNAL_ROUTE_BLOCK_ERRORS = frozenset({"bounded_runner_requires_repo"})

_IDE_CLAIM_ERRORS = frozenset(
    {
        "cursor_claim_required",
        "codex_claim_required",
        "antigravity_claim_required",
        "gemini_claim_required",
        "chatgpt_claim_required",
        "meta_claim_required",
        "kiro_claim_required",
    }
)


def classify_owner_whatsapp_alert(binding: dict[str, Any], envelope: dict[str, Any] | None = None) -> str:
    """Classify owner messaging without turning internal repair into an IDE credit gate."""
    from inneros_core_runtime import ops_dispatch_policy as odp

    env = merge_task_dispatch_fields(envelope or {})
    if binding.get("allowed"):
        return "internal_ready"
    error = str(binding.get("error") or "")
    provider = str(binding.get("provider_normalized") or "")
    if error in INTERNAL_ROUTE_BLOCK_ERRORS:
        return "internal_fix"
    if error in _IDE_CLAIM_ERRORS or error in {
        "interactive_provider_requires_ide_runner",
        "interactive_handoff_pending",
    }:
        if envelope and odp.task_forbids_paid_cloud(env):
            return "interactive_local"
        return "external_spend"
    if provider in _ide_providers() or bool(binding.get("do_not_auto_dispatch")):
        return "external_spend"
    return "internal_fix"


_ERROR_ES: dict[str, str] = {
    "cursor_claim_required": "Requiere sesión Cursor activa y autorización owner (claim); no se usa runner interno.",
    "codex_claim_required": "Requiere claim Codex con owner_approved; no se usa runner interno.",
    "antigravity_claim_required": _claim_error_es("Antigravity"),
    "gemini_claim_required": _claim_error_es("Gemini"),
    "chatgpt_claim_required": _claim_error_es("ChatGPT"),
    "do_not_auto_dispatch": "Auto-dispatch desactivado: debe ejecutar un agente interactivo o el owner.",
    "preferred_model_missing": "Falta fijar preferred_model con model_preflight_required.",
    "interactive_provider_requires_ide_runner": (
        "El proveedor es un IDE/agente externo; el carril internal no puede ejecutarlo en su lugar."
    ),
    "interactive_handoff_pending": "Esperando handoff en sesión IDE del proveedor asignado.",
    "execution_binding_unresolved": "No hay runner confirmado para la combinación provider + lane.",
    "bounded_runner_requires_repo": "Falta repositorio owner/repo válido para el ejecutor interno acotado.",
}


def preview_internal_dev_swarm_route(envelope_dict: dict[str, Any]) -> dict[str, Any]:
    """Si la tarea tuviera provider dev_swarm + lane local, ¿sería internal permitido?"""
    env = merge_task_dispatch_fields(envelope_dict)
    if not str(env.get("repo") or "").strip():
        return {"ok": False, "feasible": False, "reason": "sin repo no hay contrato Dev Swarm acotado"}
    alt = {
        **env,
        "preferred_provider": "dev_swarm",
        "assignee": "dev_swarm",
        "assigned_to": "dev_swarm",
        "execution_lane": "local_dev_swarm",
        "do_not_auto_dispatch": False,
        "dispatch_mode": "",
    }
    binding = resolve_execution_binding(alt)
    feasible = bool(binding.get("allowed"))
    return {
        "ok": True,
        "feasible": feasible,
        "binding": binding,
        "reason": "Dev Swarm local acotado en repo" if feasible else str(binding.get("message") or ""),
    }


def owner_execution_summary(
    envelope_dict: dict[str, Any],
    binding: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Texto owner: por qué no interno, alternativa interna, siguiente acción WhatsApp."""
    env = merge_task_dispatch_fields(envelope_dict)
    lane0 = str(env.get("execution_lane") or "").strip().lower()
    title0 = str(env.get("title") or "")
    if lane0 == "email_intelligence" or title0.startswith("[Correo/"):
        return {
            "provider": str(env.get("preferred_provider") or env.get("assignee") or "ralfia"),
            "execution_lane": lane0 or "email_intelligence",
            "runner": "email_intelligence_handoff",
            "allowed_internal_runner": False,
            "expected_status": "accepted",
            "error_code": None,
            "why_not_internal": "Correo en carril email_intelligence; sin dispatch automático.",
            "internal_alternative": "No aplica Dev Swarm para este seguimiento.",
            "owner_action_hint": "Revisar en bandeja OPS/correo; no requiere CONFIRMAR IDE.",
            "preferred_model": None,
            "requires_owner_authorization": False,
            "requires_external_credit_authorization": False,
        }
    binding = binding or resolve_execution_binding(env)
    provider = str(binding.get("provider_normalized") or normalize_provider(env.get("preferred_provider")) or "?")
    lane = str(binding.get("execution_lane") or env.get("execution_lane") or "—")
    err = str(binding.get("error") or "")
    why = _ERROR_ES.get(err) or str(binding.get("message") or "Revisar contrato de ejecución.")
    internal = preview_internal_dev_swarm_route(env)
    corr = str(env.get("correlation_id") or env.get("task_id") or "").strip()
    model = str(binding.get("preferred_model") or env.get("preferred_model") or binding.get("preferred_model_default") or "")

    if provider == "cursor":
        action = f"procede cursor {corr}".strip() if corr else "procede cursor"
        action_detail = f"Responde *{action}* y luego *confirmar co_…* (o MCP cursor_owner_order)."
    elif provider == "codex":
        action = f"codex_claim_ops_task / MCP codex_owner_order (correlación {corr})" if corr else "codex_owner_order"
        action_detail = f"Autoriza y claim Codex; modelo {model or 'gpt-5.6-sol'}."
    elif provider in _ide_providers():
        pin = model or _pinned_model(provider)
        action = f"{provider}_owner_order (correlación {corr})" if corr else f"{provider}_owner_order"
        action_detail = f"MCP {provider}_claim_ops_task con owner_approved; modelo {pin or 'env'}."
    else:
        action = "autoriza vía MCP o ajusta assignee/lane en la ops task"
        action_detail = action

    internal_line = (
        "Alternativa interna (Dev Swarm): sí, mismo repo con provider=dev_swarm y lane=local_dev_swarm."
        if internal.get("feasible")
        else f"Alternativa interna: no recomendada ({internal.get('reason', 'n/a')})."
    )

    alert_kind = classify_owner_whatsapp_alert(binding, env)
    external_auth = alert_kind == "external_spend"
    internal_ok = not external_auth and (
        bool(binding.get("allowed"))
        or normalize_provider(env.get("assignee") or env.get("preferred_provider") or "") in _internal_providers()
    )

    return {
        "provider": provider,
        "execution_lane": lane,
        "runner": binding.get("runner"),
        "allowed_internal_runner": internal_ok,
        "expected_status": binding.get("status"),
        "error_code": err or None,
        "why_not_internal": why,
        "internal_alternative": internal_line,
        "owner_action_hint": action_detail,
        "preferred_model": model or None,
        "owner_whatsapp_alert_kind": alert_kind,
        "requires_owner_authorization": external_auth,
        "requires_external_credit_authorization": external_auth,
        "blocked_internal_route": alert_kind == "internal_fix",
    }


def overlay_live_binding(task: dict[str, Any]) -> dict[str, Any]:
    """Recompute binding_validation on a copy so stale create-time blockers cannot linger."""
    row = dict(task)
    payload = dict(row.get("payload") or {})
    try:
        from inneros_core_runtime import ops_create_binding_validate as ocbv

        val = ocbv.validate_ops_binding(row)
    except Exception:
        return row
    val_task = val.get("task") if isinstance(val.get("task"), dict) else {}
    if val_task.get("repo"):
        row["repo"] = val_task["repo"]
        inferred_payload = val_task.get("payload") if isinstance(val_task.get("payload"), dict) else {}
        for key in ("canonical_repo", "repo_inferred_reason"):
            if inferred_payload.get(key):
                payload[key] = inferred_payload[key]
    blockers = list(val.get("blockers") or [])
    payload["binding_validation"] = {
        "ok": bool(val.get("ok")),
        "executable": bool(val.get("executable")),
        "blockers": blockers,
    }
    row["payload"] = payload
    if val.get("ok"):
        row.pop("binding_blockers", None)
    else:
        row["binding_blockers"] = blockers
    return row


_BINDING_RECOVERABLE_CLAIM_ERRORS = frozenset({
    "missing_repo_binding",
    "repo_not_allowlisted",
    "repo_must_be_owner_name",
    "binding_blocked",
})


def live_claim_projection_updates(task: dict[str, Any]) -> dict[str, Any]:
    """Mongo $set/$unset so list/resume match an active IDE claim (not create-time preview)."""
    overlaid = overlay_live_binding(task)
    preview = resolve_execution_binding(overlaid)
    summary = owner_execution_summary(overlaid, preview)
    val = (overlaid.get("payload") or {}).get("binding_validation")
    set_doc: dict[str, Any] = {
        "execution_binding_preview": preview,
        "owner_execution_summary": summary,
    }
    if str(overlaid.get("repo") or "").strip() and str(overlaid.get("repo") or "") != str(task.get("repo") or ""):
        set_doc["repo"] = overlaid["repo"]
        payload_over = overlaid.get("payload") if isinstance(overlaid.get("payload"), dict) else {}
        if payload_over.get("canonical_repo"):
            set_doc["payload.canonical_repo"] = payload_over["canonical_repo"]
        if payload_over.get("repo_inferred_reason"):
            set_doc["payload.repo_inferred_reason"] = payload_over["repo_inferred_reason"]
    unset_doc: dict[str, Any] = {}
    if isinstance(val, dict):
        set_doc["payload.binding_validation"] = {
            "ok": bool(val.get("ok")),
            "executable": bool(val.get("executable")),
            "blockers": list(val.get("blockers") or []),
        }
        if val.get("ok"):
            unset_doc["binding_blockers"] = ""
            claim_err = str(task.get("claim_error") or "").strip()
            prior_codes = {
                str((item or {}).get("code") or item)
                for item in (task.get("binding_blockers") or [])
            }
            stored_val = (task.get("payload") or {}).get("binding_validation") or {}
            for item in stored_val.get("blockers") or []:
                prior_codes.add(str((item or {}).get("code") or item))
            had_binding_blocker = bool(prior_codes & _BINDING_RECOVERABLE_CLAIM_ERRORS)
            if claim_err in _BINDING_RECOVERABLE_CLAIM_ERRORS or had_binding_blocker:
                set_doc["claim_error"] = ""
                if task.get("do_not_auto_dispatch") is True:
                    set_doc["do_not_auto_dispatch"] = False
                payload = dict(task.get("payload") or {})
                if payload.get("do_not_auto_dispatch") is True:
                    payload["do_not_auto_dispatch"] = False
                    set_doc["payload.do_not_auto_dispatch"] = False
        else:
            set_doc["binding_blockers"] = overlaid.get("binding_blockers") or val.get("blockers") or []
    out: dict[str, Any] = {"$set": set_doc}
    if unset_doc:
        out["$unset"] = unset_doc
    return out
