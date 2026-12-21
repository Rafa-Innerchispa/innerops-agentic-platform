#!/usr/bin/env bash
set -uo pipefail
cd /home/rlopez/inneros/inneros_core/platform
echo "HOST=$(hostname)"
echo "RUNTIME_SHA=$(cat .runtime_git_sha 2>/dev/null || echo none)"
echo "=== ENV A2A ==="
grep -E '^A2A_|^BROWSER_OPS' .env 2>/dev/null | sed -E 's/(=.{6}).*/\1.../' || echo "no A2A env"
echo "=== A2A STATUS ==="
curl -s --max-time 6 http://127.0.0.1:8101/a2a/status | venv/bin/python3 -c 'import json,sys; d=json.load(sys.stdin); print("agent_count=", d.get("agent_count")); print("rpc_auth=", d.get("rpc_auth")); print("agents_tail=", d.get("agents", [])[-10:])'
echo "=== RUNNERS ==="
venv/bin/python3 - <<'PY'
import sys; sys.path.insert(0, ".")
from raphiia_openai.agents.pool_agent_runners import get_runner_registry, invoke_agent
from raphiia_openai.agents import agent_catalog
r = get_runner_registry()
print("runner_count=", len(r))
print("runner_keys=", sorted(r.keys()))
print("catalog_count=", len(agent_catalog.AGENT_CATALOG))
print("catalog_keys=", sorted(agent_catalog.AGENT_CATALOG.keys()))
for aid in ["AG-04","AG-06","AG-13","AG-15","AG-16","AG-17","AG-19","AG-21","AG-22","AG-23","AG-28","AG-29","AG-45","AG-55"]:
    res = invoke_agent(aid, "", dry_run=True)
    print("PING", aid, res.get("ok"), res.get("ping"), res.get("error"), res.get("role", "")[:40])
PY
echo "=== ACTIVITY ==="
venv/bin/python3 - <<'PY'
import sys; sys.path.insert(0, ".")
from pymongo import MongoClient
from datetime import datetime, timedelta, timezone
db = MongoClient("mongodb://127.0.0.1:27017/")["pcdoctor_swarm"]
now = datetime.now(timezone.utc)
since24 = (now - timedelta(hours=24)).isoformat()
since7 = (now - timedelta(days=7)).isoformat()
col = db["agent_activity_log"]
print("total=", col.estimated_document_count())
print("24h=", col.count_documents({"finished_at": {"$gte": since24}}))
print("7d=", col.count_documents({"finished_at": {"$gte": since7}}))
pipe = [{"$match": {"finished_at": {"$gte": since24}}}, {"$group": {"_id": "$agent", "n": {"$sum": 1}}}, {"$sort": {"n": -1}}]
rows = list(col.aggregate(pipe))
print("agents24h=", len(rows))
for row in rows[:25]:
    print("  ", row["_id"], row["n"])
PY
echo "=== BROWSER STATUS ==="
venv/bin/python3 - <<'PY'
import sys; sys.path.insert(0, ".")
from raphiia_openai.agents import ag55_browser_ops_agent as ag55
s = ag55.agent_browser_status()
print("ok=", s.get("ok"), "pw=", s.get("playwright"), "recent=", len(s.get("recent_runs") or []))
PY
echo "=== TIMERS ==="
systemctl --user list-timers --all --no-pager | head -40
echo "=== SERVICES ==="
for s in ralfia-app ralfia-mcp ralfia-coordination-daemon; do echo -n "$s="; systemctl --user is-active "$s" 2>&1; done
