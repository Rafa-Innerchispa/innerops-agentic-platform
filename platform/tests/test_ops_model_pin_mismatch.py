from inneros_core_runtime import ops_model_pin as omp


def test_record_requested_vs_effective_refuses_silent_fallback():
    out = omp.record_requested_vs_effective(requested="grok-4.6", effective="composer-2.5-fast")
    assert out["ok"] is False
    assert out["error"] == "model_mismatch_no_silent_fallback"
    assert out["requested_model"] == "grok-4.6"
    assert out["effective_model"] == "composer-2.5-fast"


def test_record_requested_vs_effective_owner_ack():
    out = omp.record_requested_vs_effective(
        requested="grok-4.6",
        effective="composer-2.5-fast",
        owner_ack_mismatch=True,
    )
    assert out["ok"] is True
    assert out["matched"] is False


def test_local_handoff_is_not_a_mismatch():
    out = omp.record_requested_vs_effective(requested="local-first-handoff", effective="composer-2.5-fast")
    assert out["ok"] is True
    assert out.get("local_handoff") is True
