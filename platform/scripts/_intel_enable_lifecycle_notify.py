#!/usr/bin/env python3
"""Activa lifecycle + Alexa en Intel (.env) y reinicia cola de anuncios."""
from __future__ import annotations

import subprocess
from pathlib import Path

ENV_FILE = Path("/home/rlopez/inneros/inneros_core/platform/.env")
SNIPPET = Path("/home/rlopez/inneros/inneros_core/platform/deploy/intel/inneros-notify-lifecycle.env")
MARKER = "# INNEROS_NOTIFY_LIFECYCLE_20261227"

LINES = """
# INNEROS_NOTIFY_LIFECYCLE_20261227
NOTIFY_OPS_INNEROS_LIFECYCLE=1
NOTIFY_OPS_ALEXA_ANNOUNCE=1
NOTIFY_OPS_TASKS=1
NOTIFY_OPS_INNEROS_PUSH=1
NOTIFY_OPS_CREATE_AUTHORIZATION=0
NOTIFY_OPS_LIFECYCLE_MATRIX=0
INNEROS_ALEXA_DRAIN_INLINE=1
""".strip()


def main() -> int:
    text = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.is_file() else ""
    if MARKER not in text:
        ENV_FILE.write_text(text.rstrip() + "\n\n" + LINES + "\n", encoding="utf-8")
        print({"ok": True, "action": "appended_notify_block"})
    else:
        print({"ok": True, "action": "marker_already_present"})

    subprocess.run(
        ["systemctl", "--user", "restart", "inneros-alexa-announce-queue.service"],
        check=False,
    )
    subprocess.run(
        ["systemctl", "--user", "restart", "inneros-coordination-cycle.service"],
        check=False,
    )
    print({"restarted": ["inneros-alexa-announce-queue", "inneros-coordination-cycle"]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())