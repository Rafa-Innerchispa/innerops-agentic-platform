#!/usr/bin/env python3
from pathlib import Path

ROOTS = [
    Path("/home/rlopez/inneros/inneros_core/platform/scripts"),
    Path(
        "/home/rlopez/inneros/inneros_core/var/deploy-clones/"
        "innerops-agentic-platform-main/platform/scripts"
    ),
]
for root in ROOTS:
    if not root.is_dir():
        continue
    for path in root.glob("*.sh"):
        data = path.read_bytes()
        fixed = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        if fixed != data:
            path.write_bytes(fixed)
            print("fixed", path)