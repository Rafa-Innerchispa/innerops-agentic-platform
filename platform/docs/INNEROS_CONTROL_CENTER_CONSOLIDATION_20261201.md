# InnerOS Control Center — Audit & P0 Consolidation Architecture

**Task:** `ops_a890295464db` · **Correlation:** `INNEROS-CONTROL-CENTER-20261130`  
**Canonical Repository:** `Rafa-Innerchispa/innerops-agentic-platform`

## 1. Purpose

Rescues the historic RalfIA Control Center (`ralfia-portal.service`, `:2002`), integrates dual-node observability across Primary Intel and Compute AMD nodes, closes security gaps discovered in legacy `ops_routes`, and elevates the operator experience to CreatorCore visual and accessibility standards without creating a duplicate dashboard repository or disturbing running production services.

## 2. Security & Governance Model

| Control | Implementation |
|---|---|
| **Authentication** | Unconditional fail-closed (`401`/`503`). Supports Header tokens (`X-InnerOS-Token`, `Authorization: Bearer`) and unified SSO session cookie (`session_token`). |
| **URL Token Rejection** | `?token=...` unconditionally rejected with **HTTP 400** on all routes. |
| **Multi-Tenant RBAC** | `client` (tenant-scoped summary + studio read-only) < `operator` (dual-node fleet, allowlisted logs, allowlisted files, MCP catalog, create approval requests) < `owner` (approve/reject sensitive actions). Client-supplied role headers are ignored. |
| **Human Approval Gate** | Allowlisted sensitive actions only, strict TTL `1..120s`, atomic Compare-And-Swap single-use resolution (`409` on replay), nonce binding, SHA-256 chained audit trail. |
| **Zero Unrestricted Terminal** | No shell/exec endpoints. Logs limited strictly to allowlisted systemd user units with secret redaction. |
| **Safe File Explorer** | Read-only allowlisted roots; blocks `..`, symlinks, dotfiles, `.env`, and private directories (`403`). Links to authenticated FileBrowser SSO. |
| **Honest Provenance** | Every node and panel displays `LIVE`, `STALE`, `OFFLINE`, or `DEMO`. Never fakes green health when a node or probe fails. |

## 3. API Surface (P0)

- `GET /control-center` — CreatorCore-grade responsive UI (safe `textContent` DOM rendering, zero `innerHTML`, token in closure memory only).
- `GET /api/control-center/livez` — Minimal unauthenticated readiness probe (`{"status": "ok"}`).
- `GET /api/control-center/me` — Active principal, role, tenant, and RBAC capability flags.
- `GET /api/control-center/overview` — Consolidated dual-node telemetry, studio, MCP catalog, HA spine, and audit summary.
- `GET /api/control-center/nodes` — Real-time Intel + AMD CPU/RAM/Disk/GPU/VRAM and bounded service probes.
- `GET /api/control-center/logs/{unit}` — Allowlisted redacted journal tail (`operator+`).
- `GET /api/control-center/studio` — Audiovisual Studio engines (XTTS-v2, Piper, Wav2Lip-GAN, Whisper) without exposing private reference samples.
- `GET /api/control-center/files` — Allowlisted read-only file listing (`operator+`).
- `GET /api/control-center/mcp` — Governed MCP catalog version, profiles, and router health (`operator+`).
- `GET /api/control-center/ha-backup` — MongoDB, Temporal, NATS, and dual-node readiness (`operator+`).
- `POST /api/control-center/approvals/request` — Create pending approval (`operator+`, TTL `<=120s`).
- `POST /api/control-center/approvals/{id}/approve` & `/reject` — Atomic owner decision (`owner` only) with SHA-256 receipt.
- `GET /api/control-center/audit` — Verifiable SHA-256 chained audit trail (`operator+`).

## 4. Cutover Guardrails

Production ports (`:2002`, `:8081`, `:8099`, `:8100`, `:8101`, `:8102`, `:8103`, `:8112`, `:8200`, `:8250`, `:8800`) and AMD single-writer vLLM (`:8000`) are **NOT** modified in this P0 PR. Cutover requires explicit owner approval after reviewing this PR and preview smoke verification.
