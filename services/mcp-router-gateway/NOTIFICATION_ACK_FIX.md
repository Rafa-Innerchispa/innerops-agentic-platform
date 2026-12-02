# Streamable HTTP notification acknowledgement

The native Codex OAuth client could initialize successfully but closed its
transport when sending `notifications/initialized`. The HTTP router returned a
JSON-RPC result without an `id` (or a backend parsing error) for that notification.
An older local stdio adapter consumed those acknowledgements as a workaround.

The router now returns HTTP 202 with an empty body for accepted individual
`notifications/*` messages. The backend client accepts an empty 202 only for a
notification with no `id`; ordinary requests still require a valid JSON-RPC
response. Authentication runs before notification processing. Rejected
notifications receive an HTTP error rather than a success acknowledgement.

Reference: [MCP Streamable HTTP, sending messages](https://modelcontextprotocol.io/specification/2025-03-26/basic/transports#sending-messages-to-the-server).

HTTP regression tests use ephemeral loopback servers to check JSON and SSE
accept headers, empty notification acknowledgements, strict parsing for requests,
normal response IDs and rejection without authorization. No business tools or
physical actions are executed. The change does not alter OAuth grants, scopes,
tool profiles, execution approvals, routing policy or the local credential store.

Deploy only the reviewed `backend.py` and `server.py`, preserving node-specific
profiles and other agent work. Back up both files and restart only the normal
MCP router unit. Roll back by restoring those files and restarting that same
unit. Verify with the native client: initialize, initialized notification, tool
discovery, and a read-only tool call; service health alone is insufficient.
