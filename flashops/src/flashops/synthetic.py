from __future__ import annotations

from datetime import timedelta

from flashops.models import AlertEvent, utc_now


def burst_scenario(host: str = "intel-canary") -> list[AlertEvent]:
    """Synthetic burst: CPU spike + disk pressure + auth failures (same host)."""
    t0 = utc_now()
    return [
        AlertEvent(
            t0,
            "prometheus",
            "warning",
            "cpu_utilization",
            f"CPU > 92% on {host} for 3m",
            {"host": host, "service": "inneros-studio"},
        ),
        AlertEvent(
            t0 + timedelta(seconds=12),
            "prometheus",
            "warning",
            "disk_usage",
            f"Disk /var 88% on {host}",
            {"host": host, "mount": "/var"},
        ),
        AlertEvent(
            t0 + timedelta(seconds=25),
            "loki",
            "critical",
            "auth_failure",
            "Repeated 401 on /api/web-builder/generate",
            {"host": host, "route": "/api/web-builder/generate"},
        ),
        AlertEvent(
            t0 + timedelta(seconds=40),
            "prometheus",
            "critical",
            "cpu_utilization",
            f"CPU > 97% on {host} for 1m",
            {"host": host, "service": "inneros-studio"},
        ),
    ]