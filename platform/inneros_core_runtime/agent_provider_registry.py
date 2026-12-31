"""Registro extensible de agentes IDE/internos — integración automática de agentes nuevos."""

from __future__ import annotations

import os
import re
from typing import Any

from inneros_core_runtime import agent_identity

_DEFAULT_IDE = frozenset({"cursor", "codex", "antigravity", "gemini", "chatgpt", "meta", "kiro"})
_DEFAULT_INTERNAL = frozenset({
    "local", "dev_swarm", "dev-swarm", "temporal",
    # Actor mailboxes use underscores, while execution providers use hyphens.
    "local-amd-5", "local_amd_5", "local-intel-4", "local_intel_4",
})

_REGISTRY: dict[str, dict[str, Any]] = {}


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "_", (name or "").strip().lower()).strip("_")


def normalize_provider(value: str | None) -> str:
    """Canonical IDE/internal provider key (hyphens, known aliases)."""
    raw = str(value or "").strip().lower().replace("_", "-")
    aliases = {
        "anti-gravity": "antigravity",
        "google-antigravity": "antigravity",
        "codex-cli": "codex",
        "meta-ai": "meta",
        "meta-ai-studio": "meta",
        "muse": "meta",
        "muse-code": "meta",
        "muse-cli": "meta",
        "muse-wonder": "meta",
        "amazon-kiro": "kiro",
        "kiro-cli": "kiro",
        "kiro-ide": "kiro",
    }
    return aliases.get(raw, raw)


_META_OWNER_RE = re.compile(
    r"(?<![a-z0-9])(?:muse(?:[\s_-]?code)?|meta(?:[\s_-]?ai(?:[\s_-]?studio)?)?)(?![a-z0-9])",
    re.I,
)
_OWNER_PROVIDER_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("antigravity", ("antigravity", "anti-gravity", "anti gravedad", "anti-gravedad")),
    ("codex", ("codex",)),
    ("cursor", ("cursor", "composer")),
    ("chatgpt", ("chatgpt", "dot", "gpt")),
)


def infer_programming_provider(text: str, *, default: str = "antigravity") -> str:
    """Owner language → canonical programming assignee (Muse is Meta, not a fifth IDE)."""
    blob = f" {(text or '').lower()} "
    if _META_OWNER_RE.search(blob):
        return "meta"
    if re.search(r"(?<![a-z0-9])kiro(?![a-z0-9])", blob, re.I):
        return "kiro"
    for provider, markers in _OWNER_PROVIDER_MARKERS:
        if any(marker in blob for marker in markers):
            return provider
    return default


_DISPATCH_RE = re.compile(
    r"\b(?:m[aá]nda(?:le|lo|sela)?|env[ií]a(?:le|lo)?|asign[ae]|p[ií]dele|enc[aá]rgale|dile)\b"
    r".{0,64}\b(?:muse|meta|codex|cursor|antigravity|anti[\s-]?gravedad|anti-gravity|kiro)\b",
    re.I | re.S,
)
_GENERIC_CREATE_ASSIGNEES = frozenset(
    {
        "",
        "chatgpt",
        "chatgpt-a",
        "chatgpt-b",
        "chatgpt_a",
        "chatgpt_b",
        "ralfia",
        "rafael",
        "inneros-orchestrator",
        "inneros_orchestrator",
        "dev-swarm",
        "dev_swarm",
        "system",
        "owner",
    }
)


def resolve_owner_dispatch_provider(
    *,
    assignee: str = "",
    preferred_provider: str | None = None,
    title: str = "",
    objective: str | None = None,
    payload: dict[str, Any] | None = None,
) -> str:
    """ChatGPT/PWA/WhatsApp: «mándalo a Muse/Meta/Antigravity» gana sobre el assignee genérico."""
    intent = ""
    if isinstance(payload, dict):
        intent = str(payload.get("intent") or payload.get("owner_nl") or "")
    blob = " ".join(str(x or "") for x in (assignee, preferred_provider, title, objective, intent))
    inferred = infer_programming_provider(blob, default="")
    named = normalize_provider(preferred_provider or assignee)
    if inferred and (_DISPATCH_RE.search(blob) or named in _GENERIC_CREATE_ASSIGNEES):
        return inferred
    return named or inferred or str(assignee or "").strip().lower()


def _load_env_extra() -> None:
    extra = os.getenv("INTERACTIVE_IDE_PROVIDERS_EXTRA", "")
    for raw in extra.split(","):
        key = _slug(raw)
        if key:
            register_interactive_provider(key)


def register_interactive_provider(
    provider: str,
    *,
    default_lane: str | None = None,
    pinned_model_env: str | None = None,
    claim_tool: str | None = None,
    complete_tool: str | None = None,
) -> dict[str, Any]:
    """Registra un agente IDE nuevo sin tocar código core."""
    key = agent_identity.canonical_mailbox(provider, default=_slug(provider))
    lane = default_lane or f"{key}_interactive"
    doc = {
        "provider": key,
        "kind": "interactive_ide",
        "default_lane": lane,
        "pinned_model_env": pinned_model_env or f"{key.upper()}_OPS_PINNED_MODEL",
        "claim_tool": claim_tool or f"{key}_claim_ops_task",
        "complete_tool": complete_tool or f"{key}_complete_ops_task",
        "do_not_auto_dispatch_default": True,
    }
    _REGISTRY[key] = doc
    return {"ok": True, "registered": doc}


def register_internal_provider(provider: str, *, default_lane: str = "local_dev_swarm") -> dict[str, Any]:
    key = agent_identity.canonical_mailbox(provider, default=_slug(provider))
    doc = {"provider": key, "kind": "internal_bounded", "default_lane": default_lane, "do_not_auto_dispatch_default": False}
    _REGISTRY[key] = doc
    return {"ok": True, "registered": doc}


def interactive_providers() -> frozenset[str]:
    _load_env_extra()
    keys = set(_DEFAULT_IDE) | {k for k, v in _REGISTRY.items() if v.get("kind") == "interactive_ide"}
    return frozenset(keys)


def internal_providers() -> frozenset[str]:
    keys = set(_DEFAULT_INTERNAL) | {k for k, v in _REGISTRY.items() if v.get("kind") == "internal_bounded"}
    return frozenset(keys)


def provider_spec(provider: str) -> dict[str, Any] | None:
    key = agent_identity.canonical_mailbox(provider, default=_slug(provider))
    return _REGISTRY.get(key)


def apply_create_ops_defaults(
    assignee: str,
    *,
    execution_lane: str | None,
    preferred_provider: str | None,
    do_not_auto_dispatch: bool | None,
) -> tuple[str | None, str | None, bool | None]:
    """Defaults al crear ops task para agentes registrados o IDE conocidos."""
    prov = agent_identity.canonical_mailbox(preferred_provider or assignee)
    lane = (execution_lane or "").strip().lower() or None
    spec = provider_spec(prov)
    if spec:
        lane = lane or str(spec.get("default_lane") or "")
        if do_not_auto_dispatch is None:
            do_not_auto_dispatch = bool(spec.get("do_not_auto_dispatch_default"))
    elif prov in _DEFAULT_IDE:
        if not lane:
            lane = f"{prov}_interactive"
        if do_not_auto_dispatch is None:
            do_not_auto_dispatch = True
    elif prov in internal_providers():
        lane = lane or "local_dev_swarm"
        if do_not_auto_dispatch is None:
            do_not_auto_dispatch = False
    return lane or None, prov, do_not_auto_dispatch


# Bootstrap conocidos
register_interactive_provider("cursor", default_lane="cursor_interactive", pinned_model_env="CURSOR_OPS_PINNED_MODEL")
register_interactive_provider("codex", default_lane="codex_interactive", pinned_model_env="CODEX_OPS_PINNED_MODEL")
register_interactive_provider(
    "antigravity",
    default_lane="antigravity_interactive",
    pinned_model_env="ANTIGRAVITY_OPS_PINNED_MODEL",
)
register_interactive_provider("gemini", default_lane="gemini_interactive", pinned_model_env="GEMINI_OPS_PINNED_MODEL")
register_interactive_provider("meta", default_lane="meta_interactive", pinned_model_env="META_OPS_PINNED_MODEL")
register_interactive_provider("chatgpt", default_lane="chatgpt_interactive", pinned_model_env="CHATGPT_OPS_PINNED_MODEL")
register_interactive_provider("kiro", default_lane="kiro_interactive", pinned_model_env="KIRO_OPS_PINNED_MODEL")
_load_env_extra()
