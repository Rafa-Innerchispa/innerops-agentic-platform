import pathlib, re, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from inneros_core_runtime import mcp_profiles
from inneros_core_runtime.mcp_catalog import tool_catalog

print("PROFILES", mcp_profiles.PROFILES_VERSION)
for key in ("browser_ops", "local_fleet", "daily_companion", "ralfia_hub", "coordination"):
    p = mcp_profiles.PROFILES[key]
    print("===", key, "tools", len(p["tools"]), "max", p.get("max_tools"))
    print(p["tools"])

print("catalog count", len(tool_catalog.ALL_MCP_TOOL_NAMES), "defs", len(tool_catalog.TOOL_DEFINITIONS))
for name in (
    "agent_browser_run_task", "browser_session_start",
    "agent_sandbox_dispatch", "agent_sandbox_status", "agent_sandbox_search_models",
    "agent_sandbox_install_model", "agent_sandbox_fix_webui",
    "run_backlog_steward", "send_daily_backlog_whatsapp",
    "generate_agent_activity_report", "list_recent_agent_activity",
    "device_fabric_health", "device_fabric_get", "device_fabric_inventory",
    "device_fabric_discover", "device_fabric_providers",
):
    print(name, "in_names=", name in tool_catalog.ALL_MCP_TOOL_NAMES, "in_defs=", name in tool_catalog.TOOL_DEFINITIONS)

val = mcp_profiles.validate_profiles()
print("validate ok", val.get("ok"), "errors", len(val.get("errors") or []))
for e in (val.get("errors") or [])[:20]:
    print("ERR", e)
