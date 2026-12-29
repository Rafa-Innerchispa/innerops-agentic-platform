#!/usr/bin/env python3
import sys
sys.path.insert(0, "/home/rlopez/inneros/inneros_core/platform")
from inneros_core_runtime import homeassistant_client as ha
from inneros_core_runtime.notifications.ops_alexa_announce import _speak_now, echo_entity

print("configured", ha.configured())
print("url", ha.HA_URL)
if ha.configured():
    print("api", ha._request("GET", "/api/"))
phrase = "InnerOS prueba breve de voz."
print("speak", _speak_now(phrase, echo=echo_entity()))