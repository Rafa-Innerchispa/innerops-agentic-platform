# InnerOS ecosistema — resiliencia operativa (v1)

Objetivo: si un componente falla (ntfy, Temporal, timer, runtime desactualizado), **el owner sigue recibiendo señal** y el sistema se **autocorrige** sin intervención manual.

## Capas

| Capa | Mecanismo |
|------|-----------|
| **Código canónico** | GitHub `main` |
| **Runtime Intel** | `sync_platform_fleet_from_main.sh` (timer `inneros-platform-fleet-sync`) |
| **Espacio AMD** | rsync desde Intel si el peer responde; si no, modo degradado solo Intel |
| **Paridad código** | Tras rsync, `sync_platform_fleet_from_main.sh` escribe `.runtime_git_sha` en ambos nodos y falla si AMD ≠ Intel |
| **Forja GitLab** | Timer solo en **Intel** (`ensure_repo_forge_timers.sh`); AMD recibe el mismo `platform/` por rsync, sin tick duplicado |
| **OPS** | AG-61 remediación + drainer · AG-62 revisor · `inneros_coordination_cycle` |
| **Owner visible** | ntfy `:2586` → fallback Telegram si ntfy falla · PWA `inneros-owner-push` |
| **Autoreparación** | `inneros-ecosystem-self-heal.timer` (cada 3 min): dirs ntfy, probe POST, audit timers críticos |
| **Balanceo carga** | `ops_node_load_balancer`: si swap≥85% o load≥6, **no** fleet sync; reinicia MCP profile si RSS&gt;1.2GiB (`chatgpt_compact`) |

## Timers críticos (audit en `ops_owner_critical_timers.py`)

- `inneros-ecosystem-self-heal.timer`
- `inneros-platform-fleet-sync.timer`
- `inneros-ha-liveness.timer`
- `inneros-coordination-cycle.timer`
- `inneros-ops-remediation*` · `inneros-ops-independent-reviewer`
- Energía / solar / regletas protegidas

## Instalación en Intel (tras `git pull`)

```bash
cd ~/inneros/inneros_core/platform
bash scripts/install_inneros_coordination_timers.sh
systemctl --user enable --now inneros-ecosystem-self-heal.timer
```

## ntfy “readonly database”

Causa habitual: falta `var/ntfy/cache.db` o permisos. El unit `inneros-ntfy.service` crea dirs en `ExecStartPre`; el tick de self-heal repite la reparación y reinicia el servicio.

## Temporal “workflow not found”

`replay_pending_temporal_completion` reinicia el workflow y reenvía la señal de cierre antes de volver a encolar remediación.