#!/usr/bin/env python3
"""Diagnóstico cola Alexa + drain forzado."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, "/home/rlopez/inneros/inneros_core/platform")
env = Path("/home/rlopez/inneros/inneros_core/platform/.env")
if env.is_file():
    for line in env.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip())

import pymongo
from inneros_core_runtime.notifications import ops_alexa_announce as ax

db = pymongo.MongoClient("mongodb://127.0.0.1:27017/")["pcdoctor_swarm"]
tail = list(db["ralfia_alexa_announce_queue"].find({}, {"_id": 0}).sort("created_at", -1).limit(10))
print("enabled", ax.enabled())
print("stats", ax.queue_stats())
print("queue_tail", json.dumps(tail, default=str, ensure_ascii=False)[:4000])
os.environ["INNEROS_ALEXA_DRAIN_INLINE"] = "1"
drain = ax.drain_queue(max_items=5)
print("drain", json.dumps(drain, default=str, ensure_ascii=False)[:2500])
print("stats_after", ax.queue_stats())