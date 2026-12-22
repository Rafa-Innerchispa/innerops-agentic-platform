# Pendientes owner (no olvidar)

Actualizado: **2026-12-20** (Cursor). Fuente viva: Mongo/Temporal + este archivo; no sustituye `get_coordination_live()`.

## Pausado a propósito

### Regleta arcade Nexxt Home → Home Assistant

- **Estado:** `DEFERRED` (OPS `ops_e0deb625d863` cancelada; retomar con OPS nueva).
- **Objetivo:** CAM + USB (grabador, Raspberry Pi, Hubitat) siempre ON; Tuya/Smart Life en HA; watchdog `inneros-protected-power-circuits`.
- **Ya hecho:** código + timer en Intel (`inneros-protected-power-circuits.timer` activo); handoff `platform/docs/CODEX_HANDOFF_NEXXT_ARCADE_HA_20261220.md`, `platform/docs/PROTECTED_POWER_CIRCUITS.md`.
- **Falta cuando retomen:** integrar regleta en HA, 4 `entity_id`, drop-in `10-arcade.conf`, probar tick.

---

## Otros pendientes (orden sugerido)

| Prioridad | Tema | Falta / riesgo |
|-----------|------|----------------|
| ~~Alta~~ | **Pi01 red** (`192.168.1.97`) | **OK 2026-12-20:** ping + publish live (~80 % SOC, backup mode) |
| Alta | **Ambient Guardian → GitHub** | Parches Intel (HA 404, inglés energía, grid transitions) en PR repo competencia sin mezclar skill Alexa Plus |
| Media | **Matriz 40×2 AMD** | ~21–22/40; cerrar `completion_note` TypeError en matrix script |
| Media | **Matriz ext lane Codex/Cursor** | `resource_interactive_lane` / claim owner en canarios |
| Media | **Commerce / provisioning** | Cambios locales sin commit (solo si Rafael pide release) |
| ~~Baja~~ | **Autorización zombie** | `ops_84167b430050` **cancelada** 2026-12-20 |
| Baja | **Git `main` local** | ~28 commits detrás de `origin/main`; no asumir deploy |