# Regletas críticas (arcade CAM / USB)

> **Estado owner (2026-12-20):** trabajo **aplazado**. Seguimiento en [`docs/OWNER_PENDING_BACKLOG.md`](../../docs/OWNER_PENDING_BACKLOG.md) (entrada Nexxt). El watchdog en Intel puede quedar activo sin `entity_id` (no-op).

## Problema

Las regletas inteligentes Kasa / Tapo / Nexxt suelen dejar **tomas USB y enchufes en OFF** después de un corte o al restaurar la red. El ahorro de carga de Ambient Guardian **no** debe tocar esos circuitos, pero aun así el hardware puede quedar apagado hasta que algo los encienda de nuevo.

En Home Assistant hoy solo aparece con detalle la regleta decorativa `TP-LINK_Power Strip_D079` (esferas/tachos). La **regleta arcade** (fuente CAM + USB grabador / Raspberry / Hubitat) debe integrarse en HA si aún no tiene `switch.*`.

## Política owner

| Circuito | Estado requerido |
|----------|------------------|
| Fuente poder CAM (cámaras analógicas) | Siempre **ON** |
| USB grabador | Siempre **ON** |
| USB Raspberry Pi | Siempre **ON** |
| USB Hubitat | Siempre **ON** |

**Nunca** incluir estos `entity_id` en `AMBIENT_GUARDIAN_ENERGY_LOAD_SHED_TARGETS` (solo luces decorativas aprobadas).

## App Kasa / Nexxt (hardware)

En muchos modelos TP-Link existe **Power on behavior** por toma (o por regleta):

1. Abrir la regleta en Kasa o Nexxt Home.
2. Ajustes del dispositivo / del enchufe → **Power On** o **Comportamiento al encender**.
3. Elegir **On** (no *Last state* ni *Off*) en CAM y en cada USB crítico.

Si la app **no** muestra la opción, el firmware no la expone: el watchdog de InnerOS pasa a ser la vía principal.

## InnerOS — watchdog AG-42

Módulo: `inneros_core_runtime/ops_protected_power_circuits.py`  
Tick: `scripts/ops_protected_power_circuits_tick.py`

Variable de entorno (JSON array):

```bash
INNEROS_PROTECTED_POWER_CIRCUITS_JSON='[
  {"alias":"arcade_cam","entity_id":"switch.REEMPLAZAR_cam","label":"Arcade CAM power"},
  {"alias":"arcade_usb_recorder","entity_id":"switch.REEMPLAZAR_usb1","label":"Grabador"},
  {"alias":"arcade_usb_pi","entity_id":"switch.REEMPLAZAR_usb2","label":"Raspberry Pi"},
  {"alias":"arcade_usb_hubitat","entity_id":"switch.REEMPLAZAR_usb3","label":"Hubitat"}
]'
```

Timer usuario (Intel):

```bash
cp platform/systemd/user/inneros-protected-power-circuits.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now inneros-protected-power-circuits.timer
```

Drop-in ejemplo (`~/.config/systemd/user/inneros-protected-power-circuits.service.d/10-arcade.conf`) con el JSON real una vez mapeados los `entity_id` en HA.

AG-42 incluye este timer en `ops_owner_critical_timers.audit_critical_user_timers()`.

## Próximo paso

1. Añadir la regleta arcade a Home Assistant (integración TP-Link / Tapo).
2. Renombrar enchufes en HA (CAM, Grabador, RPi, Hubitat).
3. Pegar los cuatro `entity_id` en el drop-in y habilitar el timer.