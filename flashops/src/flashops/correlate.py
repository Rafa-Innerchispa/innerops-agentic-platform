from __future__ import annotations

from flashops.models import AlertEvent, IncidentHypothesis


def correlate_local(events: list[AlertEvent]) -> IncidentHypothesis:
    """Rule-based correlator stand-in for local Qwen (hackathon MVP)."""
    hosts = {e.tags.get("host", "unknown") for e in events}
    host = next(iter(hosts)) if len(hosts) == 1 else "multi-host"
    cpu = sum(1 for e in events if e.signal == "cpu_utilization")
    auth = sum(1 for e in events if e.signal == "auth_failure")
    disk = sum(1 for e in events if e.signal == "disk_usage")

    title = f"Resource pressure with auth errors on {host}"
    confidence = min(0.95, 0.55 + 0.1 * cpu + 0.15 * auth + 0.05 * disk)

    evidence = [
        f"{cpu} CPU alert(s) on {host}",
        f"{disk} disk alert(s) — check log rotation / build artifacts",
        f"{auth} auth failure log slice — possible overload or bad deploy",
    ]

    proposed = (
        "Scale down web-builder canary traffic, verify deploy SHA, "
        "then restart canary service only (not prod :8767)."
    )
    policy = (
        "Human approval required before restart. "
        "Nexus path reserved for optional latency comparison turn."
    )

    return IncidentHypothesis(
        incident_id=f"INC-{host}-flashops-demo",
        title=title,
        confidence=round(confidence, 2),
        correlated_events=list(events),
        evidence=evidence,
        proposed_action=proposed,
        policy_notes=policy,
    )