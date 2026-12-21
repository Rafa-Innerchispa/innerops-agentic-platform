from __future__ import annotations

import json
from unittest.mock import patch

from inneros_core_runtime.ops_protected_power_circuits import enforce_protected_power_circuits


def test_skips_when_not_configured(monkeypatch) -> None:
    monkeypatch.delenv("INNEROS_PROTECTED_POWER_CIRCUITS_JSON", raising=False)
    with patch("inneros_core_runtime.ops_protected_power_circuits.ha.configured", return_value=True):
        out = enforce_protected_power_circuits()
    assert out["ok"] is True
    assert out.get("skipped") == "no_circuits_configured"


def test_corrects_off_switch(monkeypatch) -> None:
    cfg = [{"alias": "cam", "entity_id": "switch.arcade_cam", "label": "CAM power"}]
    monkeypatch.setenv("INNEROS_PROTECTED_POWER_CIRCUITS_JSON", json.dumps(cfg))

    state_reads = iter(["off", "on"])
    calls: list[tuple[str, str, str | None]] = []

    def fake_get_state(_entity_id: str):
        return {"ok": True, "entity": {"state": next(state_reads)}}

    def fake_call(domain: str, service: str, *, entity_id: str | None = None, data=None):
        calls.append((domain, service, entity_id))
        return {"ok": True}

    with (
        patch("inneros_core_runtime.ops_protected_power_circuits.ha.configured", return_value=True),
        patch("inneros_core_runtime.ops_protected_power_circuits.ha.get_state", side_effect=fake_get_state),
        patch("inneros_core_runtime.ops_protected_power_circuits.ha.call_service", side_effect=fake_call),
        patch("inneros_core_runtime.ops_protected_power_circuits.time.sleep", return_value=None),
    ):
        out = enforce_protected_power_circuits()
    assert out["ok"] is True
    assert out["corrections"] == 1
    assert calls == [("switch", "turn_on", "switch.arcade_cam")]


def test_invalid_json_fails_closed(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_PROTECTED_POWER_CIRCUITS_JSON", "{")
    with patch("inneros_core_runtime.ops_protected_power_circuits.ha.configured", return_value=True):
        out = enforce_protected_power_circuits()
    assert out["ok"] is False
    assert out["error"] == "invalid_config"