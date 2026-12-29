from __future__ import annotations

import sys
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import agent_provider_registry as apr


def test_register_new_agent_z():
    out = apr.register_interactive_provider("agente_z", default_lane="agente_z_interactive")
    assert out["ok"] is True
    assert "agente_z" in apr.interactive_providers()
    lane, prov, do_not = apr.apply_create_ops_defaults("agente_z", execution_lane=None, preferred_provider=None, do_not_auto_dispatch=None)
    assert prov == "agente_z"
    assert do_not is True


def test_normalize_provider_aliases():
    assert apr.normalize_provider("Codex-CLI") == "codex"
    assert apr.normalize_provider("anti_gravity") == "antigravity"
    assert apr.normalize_provider("cursor") == "cursor"
    assert apr.normalize_provider("meta-ai") == "meta"
    assert apr.normalize_provider("meta-ai-studio") == "meta"


def test_meta_is_interactive_with_claim_tools():
    assert "meta" in apr.interactive_providers()
    spec = apr.provider_spec("meta")
    assert spec is not None
    assert spec["default_lane"] == "meta_interactive"
    assert spec["claim_tool"] == "meta_claim_ops_task"
    assert spec["complete_tool"] == "meta_complete_ops_task"
    assert spec["do_not_auto_dispatch_default"] is True
