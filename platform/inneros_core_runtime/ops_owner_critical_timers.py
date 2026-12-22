"""Owner-critical systemd user timers that must stay enabled (energy, Alexa queue, etc.)."""

from __future__ import annotations

import os
import subprocess
from typing import Any

# (unit, human label) — ambient-guardian lives outside innerops-agentic-platform; we only verify runtime.
_COMMON_TIMERS: tuple[tuple[str, str], ...] = (
    ("ambient-guardian-energy-notifier.timer", "Alerta corte de energía / batería / ahorro de carga (cada 5s)"),
    ("inneros-pi01-solar-ha.timer", "Telemetría solar Pi01 → Home Assistant"),
    ("inneros-alexa-announce-queue.service", "Cola Alexa OPS (anuncios serializados)"),
    ("inneros-ops-remediation-drainer.timer", "Remediación OPS AG-61 (cola de fallos)"),
    ("inneros-ops-independent-reviewer.timer", "Revisor OPS independiente AG-62 (ciclo PASS/CHANGES)"),
    ("inneros-protected-power-circuits.timer", "Regletas críticas (CAM/USB Pi/Hubitat/grabador siempre ON)"),
    ("inneros-ecosystem-self-heal.timer", "Autoreparación ntfy + timers + salud coordinación"),
    ("inneros-ha-liveness.timer", "Señal de vida HA (routing peer Intel/AMD)"),
    ("inneros-coordination-cycle.timer", "Ciclo coordinación OPS (reconciliación)"),
)
_INTEL_PRIMARY_TIMERS: tuple[tuple[str, str], ...] = (
    ("inneros-platform-fleet-sync.timer", "Sincronía main→runtime→AMD"),
    ("inneros-gitlab-contributorops-autonomous.timer", "Agente forja GitHub+GitLab (cada 15 min)"),
    ("inneros-repo-gitlab-sync.timer", "Espejo GitHub→GitLab (soberanía repos, diario)"),
)

CRITICAL_USER_TIMERS: tuple[tuple[str, str], ...] = _COMMON_TIMERS + _INTEL_PRIMARY_TIMERS


def _node_role() -> str:
    role = os.getenv("INNEROS_NODE_ROLE", "").strip().lower()
    if role in {"intel", "amd"}:
        return role
    try:
        import socket

        host = socket.gethostname().lower()
        if "amd" in host:
            return "amd"
    except OSError:
        pass
    return "intel"


def critical_timers_for_node(node: str | None = None) -> tuple[tuple[str, str], ...]:
    """AMD recibe código por rsync; no debe exigir fleet-sync ni forja GitLab."""
    role = (node or _node_role()).lower()
    if role == "amd":
        return _COMMON_TIMERS
    return CRITICAL_USER_TIMERS

PI01_SOLAR_HOST = os.getenv("INNEROS_PI01_HOST", "192.168.1.97")


def _systemctl_user_state(unit: str) -> str:
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "is-active", unit],
            capture_output=True,
            text=True,
            timeout=8,
        )
        return (proc.stdout or proc.stderr or "").strip().lower() or "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def audit_critical_user_timers(*, node: str | None = None) -> dict[str, Any]:
    """Read-only health check for timers/services the owner relies on."""
    role = (node or _node_role()).lower()
    rows: list[dict[str, Any]] = []
    for unit, label in critical_timers_for_node(role):
        state = _systemctl_user_state(unit)
        ok = state == "active"
        rows.append({"unit": unit, "label": label, "state": state, "ok": ok})
    issues = [r for r in rows if not r["ok"]]
    return {
        "ok": not issues,
        "node_role": role,
        "items": rows,
        "issues": issues,
        "recommended_action": None
        if not issues
        else "systemctl --user enable --now " + " ".join(i["unit"] for i in issues[:3]),
    }