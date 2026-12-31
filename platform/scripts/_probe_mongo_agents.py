import base64
import os
import subprocess

KEY = os.path.join(os.environ["USERPROFILE"], ".ssh", "id_ed25519_cursor")
REMOTE = r'''
import sys
sys.path.insert(0, ".")
from pymongo import MongoClient
from datetime import datetime, timedelta, timezone
db = MongoClient("mongodb://127.0.0.1:27017/")["pcdoctor_swarm"]
now = datetime.now(timezone.utc)
for label, delta in [("24h", timedelta(hours=24)), ("7d", timedelta(days=7))]:
    since = (now - delta).isoformat()
    rows = list(db["agent_activity_log"].aggregate([
        {"$match": {"finished_at": {"$gte": since}}},
        {"$group": {"_id": "$agent", "n": {"$sum": 1}, "last": {"$max": "$finished_at"}}},
        {"$sort": {"n": -1}},
    ]))
    print(f"=== {label} agents={len(rows)} total={sum(r['n'] for r in rows)} ===")
    for r in rows:
        print(f"{r['_id']}\t{r['n']}\t{str(r.get('last'))[:19]}")
'''
b64 = base64.b64encode(REMOTE.encode()).decode()
cmd = [
    "ssh", "-i", KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
    "rlopez@192.168.1.4",
    f"cd /home/rlopez/inneros/inneros_core/platform && echo {b64} | base64 -d | venv/bin/python3",
]
r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
print(r.stdout)
print("ERR:", r.stderr[-500:])
