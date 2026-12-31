import inspect

from inneros_core_runtime import contifico_accounting_sync as acct
from inneros_core_runtime import contifico_billing as billing


def test_accounting_entities_status_accepts_entity_id():
    sig = inspect.signature(acct.accounting_entities_status)
    assert "entity_id" in sig.parameters


def test_customer_search_maps_persona_id_from_uuid(monkeypatch):
    monkeypatch.setattr(
        billing,
        "_request",
        lambda *a, **k: {
            "ok": True,
            "data": [{"uuid": "per-1", "nombre": "Torres del Rio", "ruc": "0991159002001"}],
        },
    )
    monkeypatch.setattr(billing, "_entity", lambda *_a, **_k: type("E", (), {"entity_id": "pcdoctor"})())
    out = billing.customer_search(ruc="0991159002001")
    assert out["ok"] is True
    assert out["customers"][0]["persona_id"] == "per-1"
