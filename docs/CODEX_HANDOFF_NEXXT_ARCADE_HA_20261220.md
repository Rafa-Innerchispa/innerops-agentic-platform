# Handoff Codex — Regleta arcade Nexxt Home → Home Assistant + circuitos protegidos

**Correlación:** `nexxt-arcade-ha-20261220`  
**Nodo:** Intel (`192.168.1.4`, usuario `rlopez`)  
**Repo platform:** `~/inneros/inneros_core/platform`  
**NO hacer git commit** salvo que Rafael lo pida explícitamente.

## Objetivo

La regleta **arcade Nexxt Home** debe tener siempre ON:

- Toma **CAM** (fuente cámaras analógicas)
- **USB** grabador, Raspberry Pi, Hubitat

Tras cortes de energía los USB quedan OFF; hay que integrar en **Home Assistant**, excluir del load-shed, y activar el **watchdog** InnerOS que ya está desplegado pero sin `entity_id`.

## Contexto verificado (Cursor, 2026-12-20)

| Integración HA | Estado | Notas |
|----------------|--------|--------|
| **TP-Link Smart Home** | Cargada | Solo `TP-LINK_Power Strip_D079` (HS300 decorativa). **No es la arcade Nexxt.** |
| **Tuya** | Cargada | Cuenta `rafagye@gmail.com` — varios switches, **sin regleta arcade** |
| **Nexxt Home** | — | **No hay integración nativa en HA**; ruta = **Tuya / Smart Life** (nube) |

- Panel HA: `http://192.168.1.4:8123`
- Load shed energía solo apunta a luces decorativas D079 (`99-lighting-safety.conf`), no arcade.
- Código ya en Intel:
  - `inneros_core_runtime/ops_protected_power_circuits.py`
  - `scripts/ops_protected_power_circuits_tick.py`
  - Timer **`inneros-protected-power-circuits.timer`** habilitado (cada 60s)
  - Falta drop-in con `INNEROS_PROTECTED_POWER_CIRCUITS_JSON`
- Doc: `platform/docs/PROTECTED_POWER_CIRCUITS.md`

## Bootstrap Codex (obligatorio)

1. `inneros_resume_ops_task(task_id=<ops_… asignado>)` o `agent_context_bootstrap(agent_id=codex)`
2. `get_coordination_live()` — no asumir deploy por CI
3. Al cerrar: `agent_context_checkpoint` + `codex_complete_ops_task` con evidencia

## Trabajo A — Home Assistant + Nexxt (Tuya)

**Nexxt Home no se “loguea” en HA.** Flujo oficial HA: integración **Tuya** + app **Smart Life** / **Tuya Smart** + User Code + QR.

Referencia: https://www.home-assistant.io/integrations/tuya/

### Pasos (owner asistido si hace falta QR en celular)

1. HA → **Configuración** → **Dispositivos y servicios**.
2. Revisar **Tuya** (`rafagye@gmail.com`): ¿aparece regleta arcade? Si no → Reload (⋮).
3. En celular **Nexxt Home**: anotar email de cuenta y si existe **User Code** (Cuenta y seguridad).
4. Si regleta solo en Nexxt y no en Tuya cloud:
   - Instalar **Smart Life** si falta
   - Añadir regleta a Smart Life (2.4 GHz; puede requerir re-emparejar)
5. En HA: **Añadir integración** → **Tuya** (o Reconfigurar existente):
   - User Code desde Smart Life (Yo → ⚙️ → Cuenta y seguridad)
   - Escanear QR de HA con Smart Life
6. Tras aparecer dispositivo: **Reload** Tuya.
7. Renombrar canales en HA: `Arcade CAM`, `Grabador`, `Raspberry Pi`, `Hubitat` (regleta multicanal = child devices Tuya).

**No usar TP-Link Smart Home** para Nexxt (salvo que el hardware fuera Kasa/Tapo — no es el caso de NHP-E710).

### App Nexxt (hardware, opcional)

Por toma/USB: **Power on behavior** → **On** si la app lo ofrece.

## Trabajo B — Watchdog circuitos protegidos

1. Crear/editar  
   `~/.config/systemd/user/inneros-protected-power-circuits.service.d/10-arcade.conf`:

```ini
[Service]
Environment='INNEROS_PROTECTED_POWER_CIRCUITS_JSON=[{"alias":"arcade_cam","entity_id":"switch.REEMPLAZAR","label":"Arcade CAM power"},{"alias":"arcade_usb_recorder","entity_id":"switch.REEMPLAZAR","label":"Grabador"},{"alias":"arcade_usb_pi","entity_id":"switch.REEMPLAZAR","label":"Raspberry Pi"},{"alias":"arcade_usb_hubitat","entity_id":"switch.REEMPLAZAR","label":"Hubitat"}]'
```

(sustituir `switch.REEMPLAZAR` por `entity_id` reales)

2. `systemctl --user daemon-reload`
3. `systemctl --user restart inneros-protected-power-circuits.service`
4. Si alguna toma está OFF, verificar `corrections: 1` en salida JSON del tick.

## Trabajo C — Verificación AG-42

- `systemctl --user is-active inneros-protected-power-circuits.timer` → `active`
- Opcional: ciclo AG-42 / `audit_critical_user_timers` incluye este timer.

## Evidencia de cierre

- [ ] Lista de 4 `entity_id` + estados `on`
- [ ] JSON salida `ops_protected_power_circuits_tick.py`
- [ ] `journalctl --user -u inneros-protected-power-circuits.service -n 30`
- [ ] Nota: email Nexxt Home vs cuenta Tuya usada en HA

## Límites

- No tocar repo competencia `inneros-ambient-guardian-amazon-2026` salvo doc menor acordada.
- No apagar regleta master ni añadir CAM/USB a `AMBIENT_GUARDIAN_ENERGY_LOAD_SHED_TARGETS`.
- No commit/push sin Rafael.

## Prompt corto (pegar en Codex)

```
Lee docs/CODEX_HANDOFF_NEXXT_ARCADE_HA_20261220.md. Reclama la ops asignada (codex). En Intel: integra regleta arcade Nexxt vía Tuya/Smart Life en HA, mapea 4 entity_id (CAM + 3 USB críticos), completa drop-in inneros-protected-power-circuits, prueba tick y deja evidencia. inneros_resume_ops_task → trabajo → agent_context_checkpoint + codex_complete_ops_task.
```