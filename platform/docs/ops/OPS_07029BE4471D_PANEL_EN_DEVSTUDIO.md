# Corrección de arquitectura — Panel dentro de Development Studio

**Decisión corregida por indicación de Rafael:** `inicio.pcdoctor.ai` fue un hostname auxiliar elegido por Codex, no un servicio preexistente ni un requisito del usuario. Se retiró.

## Estado actual

- **Development Studio público:** `https://devstudio.pcdoctor.ai`
- **Panel principal:** `https://devstudio.pcdoctor.ai/panel`
- `inicio.pcdoctor.ai`: DNS eliminado; host retirado del túnel; servicio auxiliar `inneros-launchpad.service` detenido y deshabilitado.
- El panel se sirve ahora desde el propio gateway de Development Studio mediante `platform/scripts/inneros_launchpad.py`; ya no necesita hostname ni proceso aparte.
- El panel contiene 17 enlaces oficiales en tres secciones. Es solo HTML de enlaces: sin credenciales, cookies, secretos ni IPs internas. OpenCode sigue detrás del login InnerOS.

## Aclaración sobre innerchispa.us

La petición anterior de Rafael fue que los accesos también pudieran abrirse desde un enlace en la página de InnerChispa. Codex preparó un enlace “Accesos ↗” en `deploy/innerchispa-site/shell.py`, pero **no llegó a publicarlo** porque las credenciales FTP heredadas fueron rechazadas y no había una identidad SFTP/cPanel válida disponible. Ese trabajo queda como cambio de código pendiente de publicación autorizada; no afecta al funcionamiento de `https://devstudio.pcdoctor.ai/panel`.

## Verificación

- `GET https://devstudio.pcdoctor.ai/panel` → HTTP 200, título `Panel · InnerOS Development Studio`.
- `GET https://devstudio.pcdoctor.ai/` → 303 al login SSO InnerOS.
- `https://inicio.pcdoctor.ai` ya no resuelve.
- Gateway, OpenCode, túnel Cloudflare y renovación OAuth MCP continúan activos.
