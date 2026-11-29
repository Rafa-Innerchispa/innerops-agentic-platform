# MCP de iluminación: prueba real de persistencia

Fecha: 28 de noviembre de 2026, Ecuador (UTC−5).

## Correcciones integradas

- [Core PR #302](https://github.com/Rafa-Innerchispa/innerops-agentic-platform/pull/302),
  commit `d8f630fb227a324e6f98de0131f9eed8177cba98`: arranque oficial carga
  instalación persistente; owner/peer/SHA validados; boot habilitado; sin
  reinicio del MCP ante sincronización sin cambios.
- [Atlas PR #140](https://github.com/Rafa-Innerchispa/inneros-ambient-guardian-amazon-2026/pull/140),
  commit `a8010a1b227e637f27397b047970955bd547e7bb`: instalación atómica,
  backups y retirada exclusiva de los tres overrides Atlas redundantes.
- [Atlas PR #141](https://github.com/Rafa-Innerchispa/inneros-ambient-guardian-amazon-2026/pull/141),
  commit `f1b5d5e106dc8f70adedf19c63a92aa2befe79bb`: alias ingleses únicos
  de las esferas. Amazon confundía el nombre no catalogado con energía.

Los CI de main de #302 y #140 pasaron. Las pruebas locales incluyen 22 regresiones
de persistencia, 50 de iluminación y cinco nuevas de vocabulario Alexa. La prueba
del launcher ejecuta el entrypoint real con servidor aislado y verifica que las
capacidades se registren antes de comenzar a servir; detecta que una futura
edición omita accidentalmente el loader aunque sus pruebas unitarias pasen.

## Secuencia realizada

1. Backup de los archivos de arranque y overrides propios en ambos nodos. No se
   exportaron tokens, contraseñas ni credenciales de Home Assistant.
2. Sincronización desde main Intel → AMD; eliminación selectiva de los tres
   overrides de Atlas. Overrides OAuth/red y perfiles IDE conservados.
3. AMD reiniciado físicamente a las 22:55. Cambió el boot ID y el MCP arrancó
   automáticamente con PID 2608, enabled, sin overrides Atlas. La misma sesión
   de ChatGPT volvió a consultar las seis tomas sin volver a vincularla.
4. Intel reiniciado físicamente a las 22:57. Cambió el boot ID; MCP PID 2386,
   gateway Alexa, Atlas, Home Assistant y DMX regresaron automáticamente.
   Home Assistant terminó su carga inicial y a las 22:58 devolvió las seis tomas.
5. Sincronizaciones posteriores a las 22:59, 23:00 y 23:05 registraron
   `restarted=false` en ambos nodos. Los PID del MCP se conservaron. El despliegue
   posterior de main `c52a8d7` también conservó esta corrección sin reconfigurarla.
6. MCP público conservó 25 tools y cuatro capacidades privadas de iluminación.
   Lectura real: `exec_22031c1c7d47`, peer `exec_6ee3d9158093`.
7. Control OAuth real tras ambos reinicios: `exec_a2ced9d6e0e7`, peer
   `exec_be01ed124c7b`; esfera Disco ya apagada, `verified=true`, `changed=false`,
   `dmx_changed=false`. Cuatro tachos siguieron encendidos y ambas esferas apagadas.
8. Gateway Alexa HTTP 200 y su API de iluminación HTTP 200. Orden de apagado
   por el backend del gateway verificada sin alterar potencia ni DMX.
9. Se publicó exclusivamente el delta de vocabulario sobre los modelos actuales
   de Amazon, protegido con eTag. Comparación estructural verificó que todos los
   demás campos, PIN, diálogo e intents de aprobación/Muse permanecieran iguales.
   Builds en-US, es-US, es-MX y es-ES: `SUCCEEDED`.

## Amazon → skill pública → equipos reales

Simulaciones oficiales posteriores al build, con precondición de esfera apagada
y comparación de los seis estados antes/después:

| Idioma | ID de simulación | Resultado |
| --- | --- | --- |
| en-US | `00a8fdcd-c486-4093-b1bd-73ec57fa67e8` | `SUCCESSFUL`, `FixturePowerOffIntent`, Power off verified for esfera_disco |
| es-US | `618e7179-ab02-440c-abfd-fe001126131b` | `SUCCESSFUL`, `FixturePowerOffIntent`, Alimentación apagada y verificada para esfera_disco |

No son respuestas inventadas: Amazon llamó al endpoint público y obtuvo la
verificación del estado de Home Assistant. Estas simulaciones no constituyen
una prueba acústica delante del Echo. No se encendió ninguna luminaria ni se
modificó color/efecto DMX durante la verificación.

## Evidencia y límites

Recibos protegidos en cada nodo: `inneros_core/var/evidence/MCP_PERSISTENCE_*.json`.
Builds y modelos anteriores: `var/evidence/atlas-fixture-aliases-20261128/` en Intel.
Backups de instalación: `var/atlas-lighting-mcp/backups/`; primer backup de runtime
de esta intervención: `var/evidence/mcp-persistence-20261129T034945Z` en Intel y
`mcp-persistence-20261129T034946Z` en AMD (nombres UTC; fecha local aún 28).

El origen del borrado histórico de overrides no quedó probado; las observaciones
con inotify no lo atribuyen al timer. Se eliminó esa dependencia del arranque.
La persistencia no equivale a HA sin interrupción: durante el reinicio de Intel
existe una pausa porque Home Assistant y el backend físico siguen en ese nodo.
Nexxt pendiente y la calibración física del color de Plantas continúan fuera del
resultado de esta prueba. No se alteró la autoridad de aprobación ni Muse.
