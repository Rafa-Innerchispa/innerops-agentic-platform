"""Compatibility shim for the legacy ``raphiia_openai`` package name.

The canonical runtime package now lives at ``inneros_core_runtime``.  Keep this
shim while older scripts, tests, services, and Mongo metadata still reference
the historical package name.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

_canonical = importlib.import_module("inneros_core_runtime")
_shim_dir = str(Path(__file__).resolve().parent)

# Submódulos que viven solo en este directorio (p. ej. oauth_ui) deben resolverse aquí.
__path__ = list(_canonical.__path__) + [_shim_dir]
__all__ = getattr(_canonical, "__all__", [])

for _key, _value in vars(_canonical).items():
    if _key not in {"__name__", "__package__", "__spec__", "__path__"}:
        globals()[_key] = _value

# One implementation, two import names — avoids duplicate module objects for
# inneros_core_runtime.local_model_router vs raphiia_openai.local_model_router.
_router_mod = importlib.import_module("inneros_core_runtime.local_model_router")
sys.modules[f"{__name__}.local_model_router"] = _router_mod
