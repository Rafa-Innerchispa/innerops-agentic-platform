from inneros_core_runtime import perplexity_computer as pc


def test_query_is_dry_when_spend_off(monkeypatch):
    monkeypatch.setenv("INNEROS_PERPLEXITY_SPEND", "0")
    monkeypatch.setattr(pc, "perplexity_status", lambda: {"ok": True, "cli": "/tmp/perplexity"})
    out = pc.perplexity_query("hello world", dry_run=False)
    assert out["ok"] is True
    assert out["spent"] is False
    assert out["dry_run"] is True


def test_status_missing_cli(monkeypatch):
    monkeypatch.setattr(pc, "perplexity_cli_path", lambda: "")
    out = pc.perplexity_status()
    assert out["ok"] is False
    assert out["error"] == "perplexity_cli_missing"
