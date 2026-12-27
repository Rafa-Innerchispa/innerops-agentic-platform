#!/usr/bin/env python3
"""Authorize + claim ops_444b08483101 on Intel for headless/IDE cursor."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, "/home/rlopez/inneros/inneros_core/platform")

from inneros_core_runtime import cursor_ops_runner as cor

TID = "ops_444b08483101"
auth = cor.authorize_ops_task_for_cursor(TID, owner_actor="RAFAEL", channel="cursor_autonomous")
print("authorize", auth)
os.environ.setdefault("INNEROS_CURSOR_HEADLESS_EXECUTE", "1")
claim = cor.claim_ops_task(task_id=TID, owner_approved=True, owner_actor="RAFAEL")
print("claim", claim)