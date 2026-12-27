# Pendiente solo Rafael (owner) — último

Cosas que **no** puede cerrar Cursor/Codex sin ti.

## Físico / infra

1. **USB / cutover ERP a Proxmox `.3`** — solo cuando Fase 3 esté lista y backups verificados (`ops_bc3da7f6642e`).
2. **RDP / SSH en VM Windows** `win10-restored` (VM 100) si quieres inspección remota directa.
3. **Reconectar discos USB I:/L:** en Proxmox si hace falta otra restauración.

## Decisiones

4. **¿Reabrir ops del cluster 26-dic** (bridge, IS01, P0) tras gates? Sí/no por `task_id`.
5. **Merge PR #416 / #417** a `main` — cuando CI y Dot lo autoricen.
6. **Despliegue fleet** SHA P0 a Intel+AMD — permiso explícito + ventana sin IS01 crítico.
7. **Prueba §14 en producción** vs staging — fecha y tolerancia IS01.

## Cuentas (no en repo)

8. Confirmar que **Codex** reclama `ops_bc3da7f6642e` tras binding (notificación si sigue en awaiting).
9. **Notion:** pin página Prompts + link desde START HERE (puedes pegar desde `INNEROS_OWNER_PROMPTS.md`).

## Dev Studio

10. Localizar sesión **`dev_c41ab878ee13`** (OpenCode / logs) o autorizar cierre si obsoleta.

---

Cuando completes un ítem, comenta en owner-ops o en la ops correspondiente; los agentes leen Mongo, no este archivo automáticamente.