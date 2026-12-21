"""Offline regression of durable lighting startup and non-disruptive fleet sync."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import types
from pathlib import Path

import pytest

from inneros_core_runtime.mcp_profile_extensions import CAPABILITIES, lighting_installation, load_profile_extensions

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("refresh_mcp_test", SCRIPTS / "refresh_mcp_profile.py")
refresh_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh_module)


@pytest.fixture
def installed(tmp_path, monkeypatch):
    platform = tmp_path / "platform"
    (platform / "inneros_core_runtime").mkdir(parents=True)
    (platform / "scripts").mkdir()
    (platform / "scripts/run_mcp_runtime.py").write_text("# canonical launcher\n")
    release = tmp_path / "var/atlas-lighting-mcp/releases" / ("a" * 20)
    release.mkdir(parents=True)
    module = release / "capability_gateway_lighting.py"
    module.write_text("def register_lighting_capabilities(register):\n"
                      "    for cid in " + repr(sorted(CAPABILITIES)) + ":\n"
                      "        register({'capability_id': cid}, lambda p, c: {'ok': True})\n")
    module.chmod(0o600)
    record = {"schema_version": 1, "profile": "chatgpt_compact", "module": str(module),
              "sha256": hashlib.sha256(module.read_bytes()).hexdigest(),
              "owner_usernames": "fixture-owner", "peer_mcp_url": ""}
    receipt = tmp_path / "var/atlas-lighting-mcp/installation.json"
    receipt.write_text(json.dumps(record))
    receipt.chmod(0o600)
    gateway = types.SimpleNamespace(_CAPABILITY_REGISTRY={})
    gateway.register_capability = lambda manifest, handler: gateway._CAPABILITY_REGISTRY.update({manifest["capability_id"]: manifest})
    monkeypatch.delenv("ATLAS_LIGHTING_OWNER_USERNAMES", raising=False)
    monkeypatch.delenv("ATLAS_LIGHTING_PEER_MCP_URL", raising=False)
    return platform, receipt, module, record, gateway


def write_record(receipt, record):
    receipt.write_text(json.dumps(record))


def test_canonical_startup_without_any_systemd_dropins_registers_four_capabilities(installed):
    platform, _, _, _, gateway = installed
    assert load_profile_extensions("chatgpt_compact", platform, gateway) == {"status": "loaded", "count": 4}
    assert CAPABILITIES == set(gateway._CAPABILITY_REGISTRY)
    assert os.environ["ATLAS_LIGHTING_OWNER_USERNAMES"] == "fixture-owner"


def test_amd_peer_and_owner_survive_missing_environment(installed):
    platform, receipt, _, record, gateway = installed
    record["peer_mcp_url"] = "http://100.94.99.12:8112/mcp"
    write_record(receipt, record)
    load_profile_extensions("chatgpt_compact", platform, gateway)
    assert os.environ["ATLAS_LIGHTING_PEER_MCP_URL"] == record["peer_mcp_url"]


def test_existing_launcher_not_registered_twice(installed):
    platform, _, _, _, gateway = installed
    load_profile_extensions("chatgpt_compact", platform, gateway)
    gateway.register_capability = lambda *args: pytest.fail("duplicate registration")
    assert load_profile_extensions("chatgpt_compact", platform, gateway)["status"] == "already_loaded"


def test_ide_profiles_do_not_load_lighting_extension(installed):
    platform, _, _, _, gateway = installed
    assert load_profile_extensions("cursor_full", platform, gateway)["status"] == "not_applicable"
    assert not gateway._CAPABILITY_REGISTRY


def test_not_installed_nodes_keep_existing_behavior(tmp_path):
    assert lighting_installation(tmp_path / "platform") is None


def test_missing_receipt_cannot_silently_remove_existing_lighting(installed):
    platform, receipt, _, _, gateway = installed
    receipt.unlink()
    with pytest.raises(RuntimeError, match="receipt is missing"):
        load_profile_extensions("chatgpt_compact", platform, gateway)


@pytest.mark.parametrize("change", ["checksum", "foreign_path", "peer", "owner", "schema", "mode", "symlink"])
def test_invalid_installation_fails_before_loading(installed, tmp_path, change):
    platform, receipt, module, record, gateway = installed
    if change == "checksum":
        module.write_text("raise AssertionError('must never execute')")
    elif change == "foreign_path":
        record["module"] = str(tmp_path / "untrusted/capability_gateway_lighting.py")
    elif change == "peer":
        record["peer_mcp_url"] = "https://untrusted.invalid/mcp"
    elif change == "owner":
        record["owner_usernames"] = ""
    elif change == "schema":
        record["exec"] = "anything"
    elif change == "mode":
        receipt.chmod(0o666)
    elif change == "symlink":
        content = module.read_text()
        module.unlink()
        outside = tmp_path / "outside.py"
        outside.write_text(content)
        module.symlink_to(outside)
    write_record(receipt, record)
    with pytest.raises(RuntimeError):
        load_profile_extensions("chatgpt_compact", platform, gateway)
    assert not gateway._CAPABILITY_REGISTRY


def test_partial_registration_is_not_silently_accepted(installed):
    platform, _, _, _, gateway = installed
    gateway._CAPABILITY_REGISTRY["lighting.status.v1"] = {}
    with pytest.raises(RuntimeError, match="Partial"):
        load_profile_extensions("chatgpt_compact", platform, gateway)


class FakeSystemd:
    def __init__(self, unit_file):
        self.unit_file = unit_file
        self.restarts = []
        self.active = True
        self.enabled = False
        self.enables = []

    def __call__(self, *args):
        if args[0] == "enable":
            self.enables.append(args[1])
            self.enabled = True
            return ""
        if args[0] == "restart":
            self.restarts.append(args[1])
            self.active = True
            return ""
        if "--property=LoadState" in args:
            return "loaded"
        if "--property=ActiveState" in args:
            return "active" if self.active else "inactive"
        if "--property=UnitFileState" in args:
            return "enabled" if self.enabled else "disabled"
        return f"FragmentPath={self.unit_file}\nDropInPaths=\nWorkingDirectory={self.unit_file.parent}\nExecStart=python run_mcp_runtime.py (PID changes ignored)"


@pytest.fixture
def systemd(installed):
    platform = installed[0]
    unit = platform.parent / "compact.service"
    unit.write_text("[Service]\nExecStart=python run_mcp_runtime.py\n")
    return FakeSystemd(unit)


def test_unchanged_sync_preserves_sessions_and_reboot_does_not_require_reconfiguration(installed, systemd):
    platform = installed[0]
    first = refresh_module.refresh(platform, control=systemd, probe=lambda port: None)
    second = refresh_module.refresh(platform, control=systemd, probe=lambda port: None)
    assert first["restarted"] is True
    assert second["restarted"] is False
    assert len(systemd.restarts) == 1
    assert systemd.enables == ["ralfia-mcp-profile@chatgpt_compact.service"]
    # A new process after boot sees the same durable installation without overrides.
    new_gateway = types.SimpleNamespace(_CAPABILITY_REGISTRY={})
    new_gateway.register_capability = lambda manifest, handler: new_gateway._CAPABILITY_REGISTRY.update({manifest["capability_id"]: manifest})
    assert load_profile_extensions("chatgpt_compact", platform, new_gateway)["count"] == 4


def test_code_change_refreshes_only_compact_mcp(installed, systemd):
    platform = installed[0]
    refresh_module.refresh(platform, control=systemd, probe=lambda port: None)
    (platform / "inneros_core_runtime/new_code.py").write_text("VERSION=2")
    assert refresh_module.refresh(platform, control=systemd, probe=lambda port: None)["restarted"]
    assert set(systemd.restarts) == {"ralfia-mcp-profile@chatgpt_compact.service"}


def test_corrupt_release_does_not_restart_or_fall_back_to_full(installed, systemd):
    platform, _, module, _, _ = installed
    module.write_text("# corrupted")
    with pytest.raises(RuntimeError, match="checksum"):
        refresh_module.refresh(platform, control=systemd, probe=lambda port: None)
    assert systemd.restarts == []


def test_failed_readiness_does_not_record_success(installed, systemd):
    platform = installed[0]
    def unavailable(port):
        raise RuntimeError("unreachable")
    with pytest.raises(RuntimeError, match="unreachable"):
        refresh_module.refresh(platform, control=systemd, probe=unavailable)
    assert not list((platform.parent / "var/mcp-profile-state").glob("*.json"))


def test_inactive_mcp_is_recovered(installed, systemd):
    platform = installed[0]
    refresh_module.refresh(platform, control=systemd, probe=lambda port: None)
    systemd.active = False
    assert refresh_module.refresh(platform, control=systemd, probe=lambda port: None)["restarted"]


def test_unavailable_compact_unit_does_not_bypass_installed_policy(installed, systemd):
    def no_compact(*args):
        return "not-found"
    with pytest.raises(RuntimeError, match="requires the compact"):
        refresh_module.refresh(installed[0], control=no_compact, probe=lambda port: None)


def test_hung_mcp_recovered_once_without_false_sync_success(installed, systemd):
    platform = installed[0]
    refresh_module.refresh(platform, control=systemd, probe=lambda port: None)
    attempts = []
    def hung_once(port):
        attempts.append(port)
        if len(attempts) == 1:
            raise RuntimeError("unreachable")
    assert refresh_module.refresh(platform, control=systemd, probe=hung_once)["restarted"]
    assert len(attempts) == 2
    assert len(systemd.restarts) == 2


def test_real_canonical_entrypoint_registers_lighting_before_serving(installed, monkeypatch):
    """Catch future launcher edits that leave the loader unused but unit tests green."""
    import runpy
    import sys
    import inneros_core_runtime
    from inneros_core_runtime import mcp_profile_extensions as extensions
    platform, _, _, _, gateway = installed
    events = []
    real_loader = extensions.load_profile_extensions

    def load(profile, actual_root):
        assert actual_root == SCRIPTS.parent
        events.append('load')
        return real_loader(profile, platform, gateway)

    def profile_applied(profile):
        assert CAPABILITIES.issubset(gateway._CAPABILITY_REGISTRY)
        events.append('profile')
        return {}

    fake_server = types.ModuleType('inneros_core_runtime.mcp_server')
    fake_server._apply_runtime_tool_profile = profile_applied
    fake_server.MCP_HOST, fake_server.MCP_PORT = '127.0.0.1', 8112
    fake_server.mongo_store = types.SimpleNamespace(log_sync=lambda *args, **kwargs: None)
    fake_server.mcp = types.SimpleNamespace(add_transform=lambda *args: None,
                                          run=lambda **kwargs: events.append('serve'))
    fake_server.StarletteMiddleware = lambda *args: None
    fake_server.McpSmallOAuthDiscoveryMiddleware = object()
    transform = types.ModuleType('inneros_core_runtime.mcp_tool_annotation_transform')
    transform.ToolAnnotationTransform = object
    monkeypatch.setattr(extensions, 'load_profile_extensions', load)
    monkeypatch.setattr(inneros_core_runtime, 'mcp_server', fake_server, raising=False)
    monkeypatch.setitem(sys.modules, 'inneros_core_runtime.mcp_server', fake_server)
    monkeypatch.setitem(sys.modules, transform.__name__, transform)
    monkeypatch.setenv('MCP_TOOL_PROFILE', 'chatgpt_compact')
    runpy.run_path(str(SCRIPTS / 'run_mcp_runtime.py'), run_name='__main__')
    assert events == ['load', 'profile', 'serve']
