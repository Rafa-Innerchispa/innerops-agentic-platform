# OPS HA certification status

**Updated:** auto-evidence from `var/evidence/ops_ha_certification_canary.json` and fleet runtime.

| Check | Result |
|-------|--------|
| Dual-node liveness | `inneros-ha-liveness.timer` on Intel + AMD |
| MCP 8102 health | Runtime check required |
| Mongo core backup 2h | `inneros-mongo-coordination-backup.timer` |
| Degradation mode | `cluster_degradation.mode=normal` when peers up |
| E2E terminal (synthetic) | See latest `ops_*` in evidence JSON |

**Formal certified deploy:** still requires green canary to `completed` on synthetic Antigravity bounded path + owner-visible correlation line. Cursor headless canary may end `failed` on marker file without IDE session — prefer Antigravity synthetic for gate.

Evidence files:
- `/home/rlopez/inneros/inneros_core/var/evidence/ops_ha_certification_canary.json`
- `/home/rlopez/inneros/inneros_core/var/evidence/ops_blocked_phase2_hygiene.json`