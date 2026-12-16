"""Compatibility stub — canonical router is ``inneros_core_runtime.local_model_router``."""

from __future__ import annotations

import importlib
import sys

_canonical = importlib.import_module("inneros_core_runtime.local_model_router")
sys.modules[__name__] = _canonical