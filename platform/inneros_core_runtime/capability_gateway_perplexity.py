"""Read-only Perplexity Computer capability. Does not add a 26th owner MCP tool."""

from __future__ import annotations

from typing import Any

from inneros_core_runtime.capability_gateway import register_capability
from inneros_core_runtime.perplexity_computer import perplexity_query, perplexity_status


def _status_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    _ = parameters, context
    return perplexity_status()


def _query_handler(parameters: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    _ = context
    return perplexity_query(str(parameters.get("prompt") or ""), dry_run=True)


def register_perplexity_capabilities() -> int:
    specs = [
        (
            {
                "capability_id": "perplexity.computer.status.v1",
                "title": "Perplexity Computer CLI status",
                "description": "Locate the Perplexity CLI and report version. Never spends credits.",
                "mode": "read_only",
                "risk": "low",
                "keywords": ["perplexity", "cli", "computer"],
                "parameters_schema": {"type": "object", "properties": {}, "required": []},
            },
            _status_handler,
        ),
        (
            {
                "capability_id": "perplexity.computer.query.v1",
                "title": "Perplexity Computer dry query",
                "description": "Dry-run only. Refuses live spend unless INNEROS_PERPLEXITY_SPEND is later enabled.",
                "mode": "read_only",
                "risk": "low",
                "keywords": ["perplexity", "search", "dry_run"],
                "parameters_schema": {
                    "type": "object",
                    "properties": {"prompt": {"type": "string"}},
                    "required": ["prompt"],
                },
            },
            _query_handler,
        ),
    ]
    for manifest, handler in specs:
        register_capability(manifest, handler)
    return len(specs)
