from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class AlertEvent:
    ts: datetime
    source: str
    severity: str
    signal: str
    message: str
    tags: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts.isoformat(),
            "source": self.source,
            "severity": self.severity,
            "signal": self.signal,
            "message": self.message,
            "tags": dict(self.tags),
        }


@dataclass
class IncidentHypothesis:
    incident_id: str
    title: str
    confidence: float
    correlated_events: list[AlertEvent]
    evidence: list[str]
    proposed_action: str
    policy_notes: str

    def to_receipt(self) -> dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "title": self.title,
            "confidence": self.confidence,
            "event_count": len(self.correlated_events),
            "events": [e.to_dict() for e in self.correlated_events],
            "evidence": list(self.evidence),
            "proposed_action": self.proposed_action,
            "policy_notes": self.policy_notes,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }


def utc_now() -> datetime:
    return datetime.now(timezone.utc)