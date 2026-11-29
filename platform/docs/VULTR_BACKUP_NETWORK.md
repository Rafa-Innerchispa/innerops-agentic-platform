# Vultr atlas backup — network checklist

`atlas-cloud-runtime-backup` pulls an encrypted slice from `root@45.32.171.62`. When SSH times out:

1. Vultr panel: instance running, firewall allows **your homelab egress IP** on port 22.
2. On Intel: `ssh -F /dev/null -i ~/.config/ambient-guardian/cloud-core/backup_pull_ed25519 root@45.32.171.62`
3. Until restored, hourly jobs use **local Mongo slice** → `RalphiIA_Backups/InnerOS_Cloud_Core/` (fallback in `atlas_cloud_runtime_backup.py`).

Core OPS Mongo still copies every 2h via `inneros-mongo-coordination-backup.timer`.