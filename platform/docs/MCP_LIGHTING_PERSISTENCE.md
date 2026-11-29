# Persistencia del MCP de iluminación

## Fallos observados

El perfil compacto de AMD había perdido los tres overrides de Atlas y arrancaba
con `scripts/run_mcp_runtime.py`, sin registrar las cuatro capacidades privadas
de iluminación. Además, estaba `disabled`: un proceso activo no garantizaba su
arranque tras reiniciar el servidor.

El timer de sincronización reiniciaba ambos MCP cada cinco minutos incluso sin
cambios. La prueba con inotify y dos ciclos reales conservó los overrides:
no hay evidencia suficiente para atribuir el borrado a ese timer. Sí se comprobó
que su arranque base no sabía recuperar la extensión instalada.

## Corrección

El launcher canónico carga `mcp_profile_extensions` para `chatgpt_compact` antes
de importar el servidor. Lee `var/atlas-lighting-mcp/installation.json`, fuera
del árbol administrado por rsync. Valida propietario/permisos, esquema, perfil,
ruta de release inmutable, SHA-256 y peer permitido. Configura propietario y
ruta Intel/AMD a partir del recibo; no copia tokens ni credenciales.

El instalador de Atlas escribe ese recibo con fsync + reemplazo atómico y guarda
un respaldo del estado anterior. En runtime actualizado retira únicamente sus
tres overrides redundantes. OAuth, red y overrides de otros agentes se conservan.
El registro anterior del launcher de transición es compatible e idempotente.

`refresh_mcp_profile.py` valida la instalación antes de reiniciar, habilita su
arranque persistente y compara código/configuración efectiva. Una sincronización
sin cambios conserva la sesión MCP. Un cambio reinicia únicamente el MCP, espera
respuesta HTTP y persiste el fingerprint solo tras éxito. Un MCP activo pero
inaccesible tiene un único intento de recuperación. No toca Muse, sus permisos,
los perfiles IDE ni las decisiones de autorización.

Se conservan los 25 tools públicos. Las capacidades de potencia y DMX siguen
separadas y requieren la identidad OAuth del propietario. Nexxt no conectado
continúa marcado como pendiente; no se inventan dispositivos disponibles.

## Verificación y rollback

Pruebas offline: arranque sin overrides, identidad/peer, registro único, perfiles
IDE, checksum alterado, symlinks/ruta no permitida, permisos inseguros, registro
parcial, sincronización sin cambios, código cambiado, habilitación de boot,
fallo de readiness y recuperación de MCP inactivo/bloqueado.

Desplegar primero el recibo usando el instalador de Atlas (compatible con runtime
anterior), después sincronizar esta versión canónica. Volver a ejecutar el
instalador para retirar los tres overrides antiguos, daemon-reload y refrescar
el MCP. Comprobar capability_search y lighting.status.v1 por el conector público,
Alexa por su gateway, dos sincronizaciones y reinicio gradual de los hosts.

Rollback: restaurar los archivos canónicos respaldados y los tres overrides de
Atlas del backup de instalación, conservando los overrides OAuth/red ajenos;
daemon-reload y reiniciar solo el perfil compacto. No borrar tokens, recibos de
acciones ni bases de datos. El manifiesto nuevo puede permanecer al volver al
launcher anterior, que no lo utiliza. Mantener el perfil habilitado para boot.
