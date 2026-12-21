"""Parse natural-language owner requests from the InnerOS PWA (lan-only helpers)."""

from __future__ import annotations

import hashlib
import os
import re
from typing import Any

from inneros_core_runtime import ops_execution_node_routing as routing

_ASSIGNEE_MARKERS: list[tuple[str, frozenset[str]]] = [
    ("antigravity", frozenset({"antigravity", "anti gravedad", "anti-gravedad"})),
    ("cursor", frozenset({"cursor", "composer"})),
    ("codex", frozenset({"codex"})),
    ("chatgpt", frozenset({"chatgpt", "dot", "gpt"})),
    ("ralfia", frozenset({"ralfia", "casa", "home ops", "ops casa"})),
]


def owner_create_key_configured() -> bool:
    return bool((os.getenv("INNEROS_OWNER_PWA_CREATE_KEY") or "").strip())


def verify_owner_create_key(provided: str | None) -> bool:
    expected = (os.getenv("INNEROS_OWNER_PWA_CREATE_KEY") or "").strip()
    if not expected:
        return False
    got = (provided or "").strip()
    if not got:
        return False
    return got == expected


def infer_assignee(text: str) -> str:
    low = f" {text.lower()} "
    for assignee, markers in _ASSIGNEE_MARKERS:
        if any(m in low for m in markers):
            return assignee
    return "antigravity"


def build_title(text: str, *, max_len: int = 120) -> str:
    line = text.strip().split("\n", 1)[0].strip()
    if not line:
        line = "Tarea InnerOS desde PWA"
    if not line.startswith("[Home/"):
        line = f"[Home/Owner/PWA] {line}"
    return line[:max_len]


def parse_owner_nl_request(
    text: str,
    *,
    execution_node: str | None = None,
    assignee: str | None = None,
) -> dict[str, Any]:
    body = (text or "").strip()
    if len(body) < 8:
        return {"ok": False, "error": "text_too_short", "hint": "Describe la tarea en al menos una frase."}
    if len(body) > 4000:
        return {"ok": False, "error": "text_too_long"}

    assignee_norm = (assignee or infer_assignee(body)).strip().lower()
    title = build_title(body)
    pseudo = {
        "title": title,
        "objective": body,
        "payload": {"intent": body, "source": "owner_pwa"},
    }
    node = routing.normalize_node(execution_node) if execution_node else None
    if not node:
        node = routing.infer_execution_node_from_task(pseudo) or routing.normalize_node(
            os.getenv("INNEROS_DEFAULT_EXECUTION_NODE", "intel")
        )
    idem = hashlib.sha256(f"pwa-nl|{body[:500]}|{assignee_norm}|{node}".encode()).hexdigest()[:24]
    return {
        "ok": True,
        "assignee": assignee_norm,
        "title": title,
        "objective": body,
        "execution_node": node or "intel",
        "idempotency_key": f"owner-pwa-{idem}",
        "payload": {
            "intent": body[:2000],
            "source": "owner_pwa",
            "target_node": node,
            "owner_nl": True,
        },
    }