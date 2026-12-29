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
    assert apr.normalize_provider("muse") == "meta"
    assert apr.normalize_provider("muse-code") == "meta"


def test_chatgpt_mandalo_a_muse_overrides_generic_assignee():
    assert (
        apr.resolve_owner_dispatch_provider(
            assignee="chatgpt",
            title="Mándalo a Muse: prueba de coordinación InnerOS",
            objective="Deja evidencia sin deploy",
        )
        == "meta"
    )
    assert (
        apr.resolve_owner_dispatch_provider(
            assignee="chatgpt",
            title="Manda esta tarea a Antigravity y revisa el plano 18",
        )
        == "antigravity"
    )
    assert (
        apr.resolve_owner_dispatch_provider(
            assignee="muse",
            title="Revisa el binding",
        )
        == "meta"
    )


def test_infer_programming_provider_owner_language():
    assert apr.infer_programming_provider("mándale a Muse que arregle el video") == "meta"
    assert apr.infer_programming_provider("Mándalo a Meta: revisa CI") == "meta"
    assert apr.infer_programming_provider("mándale a Codex el ERP") == "codex"
    assert apr.infer_programming_provider("Antigravity, revisa el plano") == "antigravity"
    assert apr.infer_programming_provider("revisa metadata del clip") == "antigravity"


def test_muse_create_defaults_to_meta_interactive():
    lane, prov, do_not = apr.apply_create_ops_defaults(
        "muse", execution_lane=None, preferred_provider=None, do_not_auto_dispatch=None
    )
    assert prov == "meta"
    assert lane == "meta_interactive"
    assert do_not is True


def test_meta_is_interactive_with_claim_tools():
    assert "meta" in apr.interactive_providers()
    spec = apr.provider_spec("meta")
    assert spec is not None
    assert spec["default_lane"] == "meta_interactive"
    assert spec["claim_tool"] == "meta_claim_ops_task"
    assert spec["complete_tool"] == "meta_complete_ops_task"
    assert spec["do_not_auto_dispatch_default"] is True
