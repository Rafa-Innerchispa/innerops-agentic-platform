"""Shared pytest fixtures: CI must not contact real Mongo or Temporal."""
from __future__ import annotations

from contextlib import ExitStack
import importlib.util
import os
from pathlib import Path
import sys
import sysconfig
from unittest.mock import MagicMock, patch


def _ensure_stdlib_platform() -> None:
    """Prevent repo-root platform/ from shadowing Python stdlib platform module."""
    mod = sys.modules.get("platform")
    if mod is not None and hasattr(mod, "system"):
        return
    stdlib_path = Path(sysconfig.get_path("stdlib") or "") / "platform.py"
    if stdlib_path.is_file():
        spec = importlib.util.spec_from_file_location("platform", stdlib_path)
        if spec and spec.loader:
            stdlib_mod = importlib.util.module_from_spec(spec)
            sys.modules["platform"] = stdlib_mod
            spec.loader.exec_module(stdlib_mod)


_ensure_stdlib_platform()

import pytest


@pytest.fixture(autouse=True)
def _offline_coordination_state_in_ci(monkeypatch: pytest.MonkeyPatch):
    if os.getenv("GITHUB_ACTIONS") != "true":
        yield
        return
    monkeypatch.setenv("MONGO_URI", "mongodb://127.0.0.1:27017/")
    # Default ntfy URL + ralfia topic looks configured in CI; owner-auth tests
    # assert the Telegram copy path unless InnerOS push is explicitly under test.
    monkeypatch.setenv("INNEROS_NTFY_URL", "")
    monkeypatch.setenv("NOTIFY_OPS_PRIMARY", "telegram")
    monkeypatch.setenv("NOTIFY_OPS_INNEROS_PUSH", "0")
    state = {"ok": False, "state": {}}
    mock_db = MagicMock()
    mock_db.find_one.return_value = None
    mock_collection = MagicMock()
    mock_collection.find_one.return_value = None
    mock_db.__getitem__ = MagicMock(return_value=mock_collection)
    targets = (
        ("inneros_core_runtime.mcp_diagnostics.mongo_store.get_coordination_state", state),
        ("raphiia_openai.mongo_store.get_coordination_state", state),
        ("inneros_core_runtime.mongo_store.get_db", mock_db),
        ("raphiia_openai.mongo_store.get_db", mock_db),
    )
    # Partial CI environments may not install legacy/optional bridge modules.
    # Continue to patch all importable providers without making tests load a
    # non-existent package. The AG-60 tests mock their own external clients.
    with ExitStack() as stack:
        for target, replacement in targets:
            try:
                stack.enter_context(patch(target, return_value=replacement))
            except (ImportError, AttributeError):
                continue
        yield
