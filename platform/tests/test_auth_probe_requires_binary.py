"""The readiness probe was wrong in BOTH directions. Pin both.

1. It answered ready=True because ~/.gemini or ~/.antigravity-server existed,
   while the CLI was unreachable. Tasks were admitted and could never run.
2. `command -v antigravity` answers "missing" for a real install, because the
   CLI ships inside ~/.antigravity-server/bin/<version>/bin/remote-cli/ and is
   not on PATH. A working installation looked absent.

Readiness must mean: a real binary exists AND its interpreter can run it.
"""

from __future__ import annotations

from inneros_core_runtime import external_repair_agent as era


def test_not_ready_when_nothing_is_installed(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(era.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(era.shutil, "which", lambda _n: None)
    res = era._auth_probe("antigravity")
    assert res["auth_ready"] is False
    assert res["blocker"] == "no_cli_found"


def test_directory_alone_is_not_readiness(monkeypatch, tmp_path) -> None:
    """The original bug: a directory existed, so the probe claimed ready."""
    (tmp_path / ".gemini").mkdir()
    (tmp_path / ".antigravity-server").mkdir()
    monkeypatch.setattr(era.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(era.shutil, "which", lambda _n: None)
    res = era._auth_probe("antigravity")
    assert res["auth_ready"] is False


def test_gemini_without_node_20_is_blocked_not_ready(monkeypatch, tmp_path) -> None:
    """A real binary with an unusable runtime must not report ready."""
    bin_dir = tmp_path / ".npm-global" / "bin"
    bin_dir.mkdir(parents=True)
    gemini = bin_dir / "gemini"
    gemini.write_text("#!/bin/sh\n")
    gemini.chmod(0o755)

    monkeypatch.setattr(era.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(era.shutil, "which", lambda _n: None)
    monkeypatch.setattr(era, "_node_version_ok", lambda _b, minimum=20: (False, "18.19.1"))

    res = era._auth_probe("antigravity")
    assert res["auth_ready"] is False
    assert "requires_node_20" in (res["blocker"] or "")


def test_gemini_with_node_20_is_ready(monkeypatch, tmp_path) -> None:
    bin_dir = tmp_path / ".npm-global" / "bin"
    bin_dir.mkdir(parents=True)
    gemini = bin_dir / "gemini"
    gemini.write_text("#!/bin/sh\n")
    gemini.chmod(0o755)

    monkeypatch.setattr(era.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(era.shutil, "which", lambda _n: None)
    monkeypatch.setattr(era, "_node_version_ok", lambda _b, minimum=20: (True, "20.20.2"))

    res = era._auth_probe("antigravity")
    assert res["auth_ready"] is True
    assert res["blocker"] is None


def test_node_version_parser_rejects_18(monkeypatch) -> None:
    class _Out:
        stdout = "v18.19.1\n"

    monkeypatch.setattr(era.subprocess, "run", lambda *a, **k: _Out())
    ok, ver = era._node_version_ok("/usr/bin/node")
    assert ok is False
    assert ver == "18.19.1"
