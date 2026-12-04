# Vultr atlas backup — network checklist

`atlas-cloud-runtime-backup` pulls an encrypted slice from `root@45.32.171.62`. When SSH times out:

1. Vultr panel: instance running, firewall allows **your homelab egress IP** on port 22.
2. On Intel: `ssh -F /dev/null -i ~/.config/ambient-guardian/cloud-core/backup_pull_ed25519 root@45.32.171.62`
3. Until restored, hourly jobs use **local Mongo slice** → `RalphiIA_Backups/InnerOS_Cloud_Core/` (fallback in `atlas_cloud_runtime_backup.py`).

Core OPS Mongo still copies every 2h via `inneros-mongo-coordination-backup.timer`.

## Vultr cuenta / costo (solo lectura, dic 2026)

| Recurso | Estado observado | Uso para backup MCP |
|---------|------------------|----------------------|
| **Instancia atlas** `45.32.171.62` | SSH timeout desde homelab (firewall/egress) | Candidata a tercer backend compact; hoy backup por `atlas_cloud_runtime_backup.py` |
| **API Vultr Compute** (`vultr_cloud_provider`) | `401 Unauthorized IP` — añadir IP salida homelab en panel Vultr | Listar instancias, balance, créditos de cuenta |
| **Vultr Serverless Inference** | OK vault; **~USD 250 crédito promocional**; gasto acumulado bajo (~0.002 USD en prueba) | Inferencia cloud + RAG; **no** sustituye MCP Small en casa |

**Evitar sorpresas de factura:** usar `vultr_inference_status()` (tope de prueba ~5 USD en código), `dry_run=True` en `cloud_deploy_*`, y no crear VMs nuevas sin `cloud_deploy_plan` + aprobación owner. Créditos promocionales de inferencia **caducan** — revisar panel; instancia fija si existe puede tener **cargo mensual** aparte del pool de inferencia.

Próximo paso cloud: backend gateway `inneros_compact_vultr` + misma OAuth resource + `MONGO_URI` hacia Intel (véase `MCP_HA_INTEL_AMD.md`).