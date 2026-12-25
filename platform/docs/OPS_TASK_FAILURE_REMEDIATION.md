# OPS task failure → remediation (Cursor / Codex / Antigravity)

If ChatGPT/Cursor creates an ops task and nothing finishes, walk this table **top to bottom**.

| Symptom | Root cause | Fix |
|--------|------------|-----|
| Owner cancel link: *“solicitud expiró”* | Push `nonce` TTL ended; link is not `cancel_ops_task` | InnerOS Owner → Pendientes, or MCP `cancel_ops_task`; stale inbox: clear `ralfia_owner_push_inbox` + `atlas_ops_owner_decisions` |
| `awaiting_*_claim` forever | Owner never approved / expired auth | Re-approve via Owner Push fresh nonce; `ops_lifecycle_reconciler` can renew (section C0) |
| `in_progress` + dead `headless_execution_pid` | Headless worker crashed | `ops_headless_zombie_reconciler.reconcile_headless_zombies()` auto-release + respawn |
| `headless_spawn_last.error=worktree_required_for_autonomous_antigravity` | `repo` missing on create; claim without worktree | Set `repo` on task; improved `_infer_repo_from_task` (GitHub URLs); zombie reconciler re-claims |
| `authorized_pending_peer` | Wrong node (Intel vs AMD) | Run claim/headless on target node or set `payload.owner_execution_node` + `stamp_routing_on_task` |
| `deferred_to_peer` on spawn | HA/routing policy | SSH to peer node and claim, or set routing to local node for canary |
| `CAPABILITY_NOT_FOUND` / MCP drift | Runtime SHA ≠ main | Fleet promotion SHA sync Intel+AMD; not an ops-task issue |
| Terminal without WhatsApp/ChatGPT handoff | Notification gap | `reconcile_ops_lifecycle` sections D/E |
| `headless_dispatch_budget_exhausted` | 3 failed spawn retries | Zombie reconciler or set `headless_dispatch_attempts: 0` then respawn |
| Bounded run: `No module named pytest` | Headless used system `python3` not platform venv | Set `payload.runtime_python` or fix executor to prefer `platform/venv/bin/python3` on host |
| Fleet proof | Need fehaciente E2E | `scripts/inneros_fleet_canary_matrix.py --single intel <cursor\|codex\|antigravity>` — expect `status: completed` + Mongo handoff |
| Codex/Antigravity batch (0 LLM) | Read-only lane like quad-canary | `scripts/ops_provider_readonly_canary_batch.py --count 10 --providers cursor,codex,antigravity` on Intel; evidence under `var/evidence/ops_provider_readonly_canary_batch_*.json` |
| Cursor-parity certification (3 providers) | Read-only + bounded + fleet Intel | `scripts/ops_provider_certification_suite.py` on Intel; attestation `docs/OPS_PROVIDER_CERTIFICATION_LATEST.json` — ver `OPS_PROVIDER_CERTIFICATION_V1.md` |

**Periodic repair:** `reconcile_ops_lifecycle()` (includes headless zombie pass). Evidence JSON under `var/evidence/fleet_canary_matrix_*.json`.