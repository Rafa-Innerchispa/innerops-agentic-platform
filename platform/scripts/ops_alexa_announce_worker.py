#!/usr/bin/env python3
"""Serial Alexa announce worker — drains ralfia_alexa_announce_queue.

Run as systemd Type=simple loop, or oneshot via timer.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    from inneros_core_runtime.notifications import ops_alexa_announce as ax

    loop = os.getenv("INNEROS_ALEXA_WORKER_LOOP", "1").strip().lower() in {"1", "true", "yes", "on"}
    idle = float(os.getenv("INNEROS_ALEXA_WORKER_IDLE_SEC", "2.5") or 2.5)
    batch = int(os.getenv("INNEROS_ALEXA_WORKER_BATCH", "8") or 8)
    if not loop:
        out = ax.drain_queue(max_items=batch)
        print(json.dumps(out, default=str))
        return 0 if out.get("ok") or out.get("skipped") else 1
    while True:
        out = ax.drain_queue(max_items=batch)
        pending = int((out.get("stats") or {}).get("pending") or 0)
        if pending <= 0:
            time.sleep(idle)
        # if items were spoken, drain_queue already slept between them;
        # brief pause before next claim round
        elif not out.get("spoken_count"):
            time.sleep(idle)


if __name__ == "__main__":
    raise SystemExit(main())
