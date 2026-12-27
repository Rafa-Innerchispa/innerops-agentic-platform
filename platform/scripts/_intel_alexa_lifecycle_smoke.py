#!/usr/bin/env python3
"""Encola un anuncio Alexa de prueba (lifecycle claimed) — no es ops productiva."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, "/home/rlopez/inneros/inneros_core/platform")

# Cargar .env del runtime
from pathlib import Path

env = Path("/home/rlopez/inneros/inneros_core/platform/.env")
if env.is_file():
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.strip().startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip())

from inneros_core_runtime.notifications.inneros_owner_lifecycle import notify_lifecycle

task = {
    "task_id": "ops_smoke_alexa_lifecycle",
    "title": "Prueba InnerOS: coordinación activa",
    "assignee": "cursor",
    "correlation_id": "alexa-lifecycle-smoke-20261227",
    "status": "claimed",
}
out = notify_lifecycle(task, event="claimed", detail="Smoke tras reactivar cola.", force=True)
print(out)