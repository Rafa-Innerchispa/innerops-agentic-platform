# OPS ops_07029be4471d — Home general role-aware en inneros.creatorcore.ai

## Implementado

- `https://inneros.creatorcore.ai` ahora muestra un **home general minimalista orientado a tareas** tras login InnerOS.
- Catálogo filtrado en servidor por rol: `viewer` 3 accesos, `user` 9, `tech` 11, `admin/owner` 14.
- **Panel antiguo completo preservado en `/clasico`**, restringido a owner/admin.
- Login corregido: antes solo comparaba SHA-256 y fallaba con cuentas cuyo hash ya estaba migrado a scrypt. Ahora usa `oauth_store.verify_and_upgrade_password` (scrypt + legacy) y el registro nuevo usa scrypt. Cookie `HttpOnly`, `SameSite=Lax`.
- Creado `home_catalog.py` y `portal/home_v2.html`; backup `portal_server.py.bak.codex.20261222_home`.
- Restringido `/clasico` a admin; técnicos/usuarios/viewers vuelven al home.

## Revisión de publicado

Se incluyen en el menú solo accesos verificados: CreatorCore Studio/Editor/Web Builder, Archivos, Asistente/DevStudio, LiveOps, Guardian publicado, Ralfi MCP y páginas públicas InnerChispa.

No se ponen en el menú general: `guardian.pcdoctor.ai` y `inneros-act3.creatorcore.ai` (502 al revisar), `meta-guardian.pcdoctor.ai` (403/challenge), ni servicios internos de infraestructura (Cockpit, Portainer, Mongo, Postgres, APIs internas). El panel clásico admin conserva los accesos originales para diagnóstico.

## Evidencia

Matriz de roles y navegador real en `outputs/evidence/p9_home_general_role_matrix.json`, `p9_home_general_admin_browser.json`, `p9_home_general_admin.png`, `p9_portal_clasico_admin.png`. Evidencia versionada en `platform/var/evidence/ops_07029be4471d_portal_home_validation.json`. Cuentas temporales eliminadas.
