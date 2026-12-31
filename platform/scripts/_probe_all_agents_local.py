import json, pathlib, sys, signal
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from inneros_core_runtime.agents import agent_catalog
from inneros_core_runtime.agents import pool_agent_runners as runners
from inneros_core_runtime.agents import canonical_profiles as cp
from raphiia_openai import a2a_bridge, a2a_server

cat = agent_catalog.AGENT_CATALOG
registry = runners.get_runner_registry()
cards = a2a_bridge._all_cards()
print("CATALOG", len(cat), "REGISTRY", len(registry), "CARDS", len(cards))
print("CATALOG_NO_RUNNER", sorted(set(cat) - set(registry)))
print("RUNNER_NO_CATALOG", sorted(set(registry) - set(cat)))
print("CARDS_NO_CATALOG", sorted(k for k in cards if k.startswith("AG-") and k not in cat))
print("CATALOG_NO_CARD", sorted(set(cat) - set(cards)))
for aid in sorted(cat):
    if aid not in cards:
        print("MISSING_CARD", aid, cat[aid]["display_name"])

# audit canonical profiles
for r in cp.audit_all_agents():
    if not r["has_pool_runner"] or not r["recovered_from_agents_pool"]:
        print("PROFILE_GAP", r)

# check A2A proto card required fields
for aid in sorted(cards):
    try:
        card = a2a_server.build_agent_card(aid, cards=cards)
        if not card.name or not card.description or not card.skills:
            print("BAD_CARD", aid)
    except Exception as exc:
        print("CARD_ERR", aid, type(exc).__name__, exc)
print("CARD_BUILD_DONE")
