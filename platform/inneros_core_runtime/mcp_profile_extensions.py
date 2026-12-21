"""Restore installed owner lighting capabilities at canonical compact MCP startup.

The durable installation receipt is outside the fleet-managed platform tree and
independent of systemd ExecStart overrides. It contains no bearer credentials.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import stat
from pathlib import Path

CAPABILITIES = frozenset({
    "lighting.status.v1", "lighting.power.v1", "lighting.dmx.color.v1",
    "lighting.dmx.scene.v1",
})
PEERS = {"", "http://100.94.99.12:8112/mcp"}


def _private_file(path: Path) -> bytes:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise RuntimeError("Unsafe MCP lighting installation file")
    if info.st_size > 128 * 1024:
        raise RuntimeError("Oversized MCP lighting installation file")
    return path.read_bytes()


def lighting_installation(platform: Path) -> dict | None:
    base = platform.parent / "var/atlas-lighting-mcp"
    receipt = base / "installation.json"
    if not receipt.exists() and not receipt.is_symlink():
        if any((base / "releases").glob("*/capability_gateway_lighting.py")):
            raise RuntimeError("Installed MCP lighting receipt is missing; refusing silent capability loss")
        return None
    record = json.loads(_private_file(receipt))
    if set(record) != {"schema_version", "profile", "module", "sha256", "owner_usernames", "peer_mcp_url"}:
        raise RuntimeError("Invalid MCP lighting installation schema")
    if record["schema_version"] != 1 or record["profile"] != "chatgpt_compact":
        raise RuntimeError("Unsupported MCP lighting installation profile")
    owners = record["owner_usernames"]
    if not isinstance(owners, str) or not re.fullmatch(r"[A-Za-z0-9.,@_+\-]+", owners):
        raise RuntimeError("Missing or invalid MCP lighting owner")
    if record["peer_mcp_url"] not in PEERS:
        raise RuntimeError("Unapproved MCP lighting peer")
    module = Path(record["module"])
    # Only a versioned, installed lighting release may execute. Never import an
    # arbitrary path or a mutable worktree from a request/config parameter.
    if module.name != "capability_gateway_lighting.py" or not re.fullmatch(r"[a-f0-9]{20}", module.parent.name):
        raise RuntimeError("Invalid MCP lighting release path")
    if module.parent.parent.resolve() != (base / "releases").resolve() or module.resolve() != module:
        raise RuntimeError("MCP lighting release escapes installation root")
    source = _private_file(module)
    if hashlib.sha256(source).hexdigest() != record["sha256"]:
        raise RuntimeError("MCP lighting release checksum mismatch")
    return record


def load_profile_extensions(profile: str, platform: Path, gateway=None) -> dict:
    if profile != "chatgpt_compact":
        return {"status": "not_applicable", "count": 0}
    record = lighting_installation(platform)
    if record is None:
        return {"status": "not_installed", "count": 0}
    if gateway is None:
        from inneros_core_runtime import capability_gateway as gateway
    # The installation receipt, rather than disposable systemd overrides, is the
    # authoritative configuration. Existing OAuth validation remains in adapter.
    os.environ["ATLAS_LIGHTING_OWNER_USERNAMES"] = record["owner_usernames"]
    os.environ["ATLAS_LIGHTING_PEER_MCP_URL"] = record["peer_mcp_url"]
    present = CAPABILITIES.intersection(gateway._CAPABILITY_REGISTRY)
    if present == CAPABILITIES:  # compatibility with the previous release launcher
        return {"status": "already_loaded", "count": len(present)}
    if present:
        raise RuntimeError("Partial MCP lighting registration; refusing degraded startup")
    spec = importlib.util.spec_from_file_location("atlas_owner_lighting_extension", record["module"])
    if spec is None or spec.loader is None:
        raise RuntimeError("MCP lighting release could not be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.register_lighting_capabilities(gateway.register_capability)
    if not CAPABILITIES.issubset(gateway._CAPABILITY_REGISTRY):
        raise RuntimeError("Incomplete MCP lighting registration")
    return {"status": "loaded", "count": len(CAPABILITIES)}
