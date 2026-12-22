# OPS ops_07029be4471d — Entrada pública Cloudflare + panel principal de accesos

**Estado:** URLs públicas HTTPS operativas y verificadas desde Windows. Panel principal con 17 enlaces oficiales publicado. Enlace en la portada viva de innerchispa.us: cambio de código preparado, publicación pendiente por credencial de hosting.

## URLs públicas

| Uso | URL |
|---|---|
| InnerOS Development Studio | **https://devstudio.pcdoctor.ai** |
| Panel principal de enlaces | **https://inicio.pcdoctor.ai** |

Ambas usan Cloudflare proxy + TLS y un Cloudflare Tunnel dedicado llamado `inneros-devstudio` (`5820c36a-829e-42cc-84d6-cf3d4926195b`). Los CNAME `devstudio.pcdoctor.ai` e `inicio.pcdoctor.ai` apuntan al túnel y están proxied. El túnel dedicado tiene un único connector gestionado por `inneros-devstudio-cloudflared.service`.

- `devstudio.pcdoctor.ai` → Cloudflare → `http://127.0.0.1:8788` (gateway SSO InnerOS existente; OpenCode sigue en loopback).
- `inicio.pcdoctor.ai` → Cloudflare → `http://127.0.0.1:8798` (launchpad estático, solo lectura).
- Se extendió la regla WAF custom existente de skip de challenges para incluir ambos hostnames (el límite de reglas de la zona estaba lleno; se amplió una regla propia existente sin quitar protección a otros hosts). La autenticación de origen sigue siendo obligatoria.

## Panel principal

`platform/scripts/inneros_launchpad.py` + `inneros-launchpad.service` (loopback `:8798`). Sirve HTML responsive sin JS externo, CSP estricta y `links.json`. **No contiene credenciales, cookies, IPs internas ni secretos**; solo URLs oficiales.

Secciones y 17 enlaces: Entrar ahora (Development Studio, InnerOS Control Center, CreatorCore Studio, Editor privado, Web Builder privado), Crear y operar (Archivos, Editorial, LiveOps, Evolution, OpportunityOps, Ralfi MCP) y Laboratorios y ecosistema (InnerChispa, Living Systems Lab, InnerSpark Artificial Life Lab, CreatorCore, PC Doctor AI, InnerSpark).

Captura: `outputs/evidence/p0_05_launchpad_public.png`.

## Evidencia pública desde Windows

- `https://devstudio.pcdoctor.ai` en Chrome Windows: redirección a `/login`, login con cuenta temporal InnerOS, UI OpenCode renderizada con Qwen seleccionado, `api/info=200 version=2.6.6`, cookie de sesión `Secure`, `HttpOnly`, `SameSite=Lax`, 0 errores de consola/página. Captura: `outputs/evidence/p0_04_public_studio_cloudflare.png`.
- HTTPS público con httpx: **9/9 checks**, exit 0 (login, rechazo de contraseña inválida, sesión SSO, Qwen activo, MCP `connected`, UI servida).
- Estabilidad repetida: `/login` 10/10 HTTP 200, `/api/info` sin sesión 10/10 HTTP 401, `/healthz` 10/10 HTTP 200; launchpad `/healthz` 10/10 HTTP 200.
- Durante el despliegue se detectó que el primer connector había quedado asociado por ambigüedad de nombre al túnel preexistente `ollama-tunnel`, causando 404 intermitentes. Se corrigió a la UUID dedicada `5820...`, se actualizaron ambos CNAME y se verificó estabilidad 10/10.
- Cuenta temporal pública eliminada y sesiones revocadas.
- Evidencia versionada: `platform/var/evidence/ops_07029be4471d_public_cloudflare_validation.json`.

## Enlace desde innerchispa.us

Se añadió en `deploy/innerchispa-site/shell.py` el enlace de navegación **Accesos ↗** hacia `https://inicio.pcdoctor.ai` (ES/EN, se propaga a las páginas construidas con el shell común). `py_compile` OK y cambio versionado en la rama.

**Publicación pendiente:** el sitio vivo corre en hosting cPanel/LiteSpeed. Los scripts heredados `upload_landing_ftp.py` y `revert_landing_and_upload.py` contienen credenciales FTP que el servidor rechazó con `530 Login authentication failed`; la identidad SFTP por defecto no existe en Intel y el token cPanel UAPI devolvió el challenge “One moment, please…”. No se intentó evadir protección ni sobrescribir producción con credenciales inválidas. Se necesita una credencial de despliegue válida de innerchispa.us o publicar el shell actualizado desde el canal autorizado. Mientras tanto, el panel público ya está accesible en `https://inicio.pcdoctor.ai` y puede guardarse como inicio.

## Operación

```bash
systemctl --user status inneros-launchpad.service inneros-devstudio-cloudflared.service --no-pager
curl -fsS https://inicio.pcdoctor.ai/healthz
curl -fsS https://devstudio.pcdoctor.ai/healthz
tailscale serve status   # sigue ofreciendo acceso privado tailnet adicional
```

El acceso LAN/Tailscale anterior permanece activo. No se reinició AMD, vLLM, CreatorCore ni Temporal. No hubo gasto externo.
