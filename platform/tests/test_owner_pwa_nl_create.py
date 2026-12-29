from __future__ import annotations

import pytest


def test_parse_assignee_muse_is_meta():
    from inneros_core_runtime.owner_pwa_nl_create import parse_owner_nl_request

    out = parse_owner_nl_request("Mándale a Muse que revise el binding de InnerOS")
    assert out["ok"]
    assert out["assignee"] == "meta"


def test_parse_assignee_and_node_amd():
    from inneros_core_runtime.owner_pwa_nl_create import parse_owner_nl_request

    out = parse_owner_nl_request("En AMD antigravity prueba canario de coordinación")
    assert out["ok"]
    assert out["assignee"] == "antigravity"
    assert out["execution_node"] == "amd"
    assert out["title"].startswith("[Home/")


def test_verify_create_key(monkeypatch):
    monkeypatch.setenv("INNEROS_OWNER_PWA_CREATE_KEY", "test-key-abc")
    from inneros_core_runtime.owner_pwa_nl_create import owner_create_key_configured, verify_owner_create_key

    assert owner_create_key_configured()
    assert verify_owner_create_key("test-key-abc")
    assert not verify_owner_create_key("wrong")