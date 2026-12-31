from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)) if False else sys.path.insert(0, str(ROOT))

from inneros_core_runtime.agents import agent_catalog
from inneros_core_runtime.agents import pool_agent_runners as runners_mod
from inneros_core_runtime.agents import canonical_profiles
from inneros_core_runtime import a2a_bridge, a2a_server, mcp_profiles

catalog = agent_catalog.AGENT_CATALOG
registry = runners_mod.get_runner_registry()
cards = a2a_bridge._all_cards()

print("CATALOG", len(catalog), sorted(catalog))
print("RUNNERS", len(registry), sorted(registry))
print("CARDS", len(cards), sorted(cards))
print("CATALOG_NO_RUNNER", sorted(set(catalog) - set(registry)))
print("RUNNER_NO_CATALOG", sorted(set(registry) - set(catalog)))
print("RUNNER_NO_CARD", sorted(set(registry) - set(cards)))
print("CARD_NOT_RUNNER", sorted(set(cards) - set(registry)))

print("\nPOOL_DIRS:")
pool_root = Path(__file__).resolve().parents[2] / "agents_pool"
for d in sorted(pool_root.iterdir()):
    if not d.is_dir():
        continue
    aid = d.name.split("_")[0].upper()
    files = []
    for rel in ("README.md", "config/agent.yaml", "config/tasks.yaml", "src/logic.py"):
        if (d / rel).is_file():
            files.append(rel)
    print(f"{d.name}: {files}")

print("\nCANONICAL PROFILES:")
rows = canonical_profiles.audit_all_agents()
print("audit rows", len(rows))
from collections import Counter
print(Counter(r["executor_type"] for r in rows))
print("has_pool_runner true", sum(1 for r in rows if r["has_pool_runner"]))
print("recovered true", sum(1 for r in rows if r["recovered_from_agents_pool"]))
for r in rows:
    if not r["has_pool_runner"] or not r["recovered_from_agents_pool"]:
        print("  ", r)

print("\nMCP PROFILES VALIDATION:")
v = mcp_profiles.validate_profiles()
print(v.get("ok"), v.get("errors"))

print("\nINVOKE TESTS:")
for aid, msg in [
    ("AG-06", "hola"),
    ("AG-13", "hola"),
    ("AG-15", "status"),
    ("AG-16", "cotizar cliente"),
    ("AG-17", "status"),
    ("AG-19", "status"),
    ("AG-21", "status"),
    ("AG-22", "status"),
    ("AG-23", "status"),
    ("AG-28", "status"),
    ("AG-29", "status"),
    ("AG-56", ""),
    ("AG-57", ""),
    ("AG-58", ""),
    ("AG-60", ""),
    ("AG-61", ""),
]:
    try:
        res = runners_mod.invoke_agent(aid, msg, dry_run=True)
        print(aid, res.get("ok"), res.get("error"), str(res)[:160])
    except Exception as exc:
        print(aid, "EXC", type(exc).__name__, exc)

print("\nCARD SAMPLE AG-55:")
print(json.dumps(a2a_bridge._all_cards().get("AG-55"), ensure_ascii=False, indent=2)[:1500])
print("\nBUILT CARD AG-55:")
print(a2a_server.build_agent_card("AG-55"))
