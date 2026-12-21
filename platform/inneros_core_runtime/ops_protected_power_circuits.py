"""Keep owner-critical smart-outlet circuits on (CAM, Pi, Hubitat, recorder).

Kasa/Tapo/Nexxt strips often power USB banks OFF after utility loss; load-shed must
never target these entities. This module only reads state and issues turn_on.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any

from inneros_core_runtime import homeassistant_client as ha


@dataclass(frozen=True)
class ProtectedCircuit:
    alias: str
    entity_id: str
    label: str
    required_state: str = "on"


def _parse_circuits() -> list[ProtectedCircuit]:
    raw = (os.getenv("INNEROS_PROTECTED_POWER_CIRCUITS_JSON") or "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("INNEROS_PROTECTED_POWER_CIRCUITS_JSON must be valid JSON") from exc
    if not isinstance(parsed, list):
        raise ValueError("protected power circuits must be a JSON array")
    out: list[ProtectedCircuit] = []
    for item in parsed:
        if not isinstance(item, dict):
            raise ValueError("each protected circuit must be an object")
        entity_id = str(item.get("entity_id") or "").strip()
        alias = str(item.get("alias") or entity_id).strip()
        label = str(item.get("label") or alias).strip()
        required = str(item.get("required_state") or "on").strip().lower()
        if not entity_id.startswith(("switch.", "light.", "input_boolean.")):
            raise ValueError(f"unsupported entity for protected circuit: {entity_id}")
        if required not in {"on", "off"}:
            raise ValueError(f"required_state must be on or off: {alias}")
        out.append(
            ProtectedCircuit(
                alias=alias,
                entity_id=entity_id,
                label=label,
                required_state=required,
            )
        )
    return out


def enforce_protected_power_circuits(*, dry_run: bool = False) -> dict[str, Any]:
    """Ensure configured circuits match required_state; idempotent turn_on/turn_off."""
    if not ha.configured():
        return {"ok": False, "error": "ha_not_configured", "circuits": []}
    try:
        circuits = _parse_circuits()
    except ValueError as exc:
        return {"ok": False, "error": "invalid_config", "detail": str(exc)[:200]}

    if not circuits:
        return {"ok": True, "skipped": "no_circuits_configured", "circuits": []}

    enabled = os.getenv("INNEROS_PROTECTED_POWER_CIRCUITS_ENABLED", "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if not enabled:
        return {"ok": True, "skipped": "disabled", "circuits": []}

    settle_s = max(0.0, float(os.getenv("INNEROS_PROTECTED_POWER_VERIFY_DELAY_SECONDS", "0.35")))
    rows: list[dict[str, Any]] = []
    corrections = 0
    verification_failed = 0

    for circuit in circuits:
        before_resp = ha.get_state(circuit.entity_id)
        before_state = "unknown"
        if before_resp.get("ok"):
            before_state = str((before_resp.get("entity") or {}).get("state") or "unknown").lower()
        row: dict[str, Any] = {
            "alias": circuit.alias,
            "label": circuit.label,
            "entity_id": circuit.entity_id,
            "required_state": circuit.required_state,
            "before": before_state,
        }
        if before_state == circuit.required_state:
            row["status"] = "ok"
            row["after"] = before_state
            rows.append(row)
            continue

        domain = circuit.entity_id.split(".", 1)[0]
        service = "turn_on" if circuit.required_state == "on" else "turn_off"
        if dry_run:
            row["status"] = "would_correct"
            row["after"] = before_state
            row["service"] = f"{domain}/{service}"
            rows.append(row)
            continue

        cmd = ha.call_service(domain, service, entity_id=circuit.entity_id)
        row["command_ok"] = bool(cmd.get("ok"))
        if not cmd.get("ok"):
            row["status"] = "command_failed"
            row["after"] = before_state
            row["error"] = cmd.get("error") or cmd.get("detail")
            verification_failed += 1
            rows.append(row)
            continue

        if settle_s:
            time.sleep(settle_s)
        after_resp = ha.get_state(circuit.entity_id)
        after_state = "unknown"
        if after_resp.get("ok"):
            after_state = str((after_resp.get("entity") or {}).get("state") or "unknown").lower()
        row["after"] = after_state
        if after_state == circuit.required_state:
            row["status"] = "corrected"
            corrections += 1
        else:
            row["status"] = "verification_failed"
            verification_failed += 1
        rows.append(row)

    ok = verification_failed == 0
    return {
        "ok": ok,
        "dry_run": dry_run,
        "circuits_configured": len(circuits),
        "corrections": corrections,
        "verification_failed": verification_failed,
        "circuits": rows,
    }