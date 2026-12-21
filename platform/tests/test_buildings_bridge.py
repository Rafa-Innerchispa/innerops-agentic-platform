from __future__ import annotations

import sys
from pathlib import Path

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_buildings_bridge.launch_context import resolve_access_one_launch


def test_access_one_launch_for_baires_tenant() -> None:
    out = resolve_access_one_launch(principal_id="test", tenant_id="baires")
    assert out["ok"] is True
    assert out["module_id"] == "access_one"
    assert out["tenant_id"] == "baires"