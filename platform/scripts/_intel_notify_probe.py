#!/usr/bin/env python3
import os
import sys

sys.path.insert(0, "/home/rlopez/inneros/inneros_core/platform")
from inneros_core_runtime.notifications import ops_alexa_announce as ax
from inneros_core_runtime.notifications.inneros_owner_lifecycle import LIFECYCLE_ON
from inneros_core_runtime.notifications import inneros_ntfy_client as ntfy

print("NOTIFY_OPS_ALEXA_ANNOUNCE", os.getenv("NOTIFY_OPS_ALEXA_ANNOUNCE", "(default1)"))
print("NOTIFY_OPS_INNEROS_LIFECYCLE", os.getenv("NOTIFY_OPS_INNEROS_LIFECYCLE", "(default1)"))
print("alexa_enabled", ax.enabled())
print("lifecycle_on", LIFECYCLE_ON())
print("ntfy_configured", ntfy.configured())