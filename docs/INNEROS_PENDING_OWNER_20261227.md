# Pendiente solo Rafael — lista mínima (dic 2026)

**Cómo mandar tareas sin ops_:** [`INNEROS_MANDAR_TAREAS_OWNER.md`](INNEROS_MANDAR_TAREAS_OWNER.md)

**Trabajo vivo (nombres cortos):** `OPS-CAPACIDAD-INTEL` · `INNEROS-READINESS-CARRIL-MIGRAR` · `TEMPORAL-ORPHAN-RECONCILE-P0-TEMPORAL` (ignorar filas `COHERENCE-*` / `CERT-*` = pruebas).

**Glosario:** [`INNEROS_GLOSARIO_OWNER.md`](INNEROS_GLOSARIO_OWNER.md) (cluster 26-dic, prueba §14, dev_c41).

## Ya hecho por agentes (no te toca)

- Prompts en Notion bajo START HERE: [Prompts Rafael · InnerOS](https://app.notion.com/p/443cb2deeb0f813ea782e85609ff84dc)
- Autorización + **claim** `ops_444b08483101` en Intel (lease activa, worktree en servidor)
- **Inbox Codex** `msg_3a99f8a68085550d` → reclamar `ops_bc3da7f6642e`
- **Prueba §14** automática 9/9 en Intel (`inneros_coexistence_acceptance_probe.py`)
- Fast lane endurecido + binding Mongo Carril D
- `dev_c41ab878ee13`: **sin fila** en `ralfia_ops_tasks` → tratar como sesión cerrada/archivo

## Solo tú (físico o decisión grande)

1. **USB / cutover ERP a VM `.3`** — cuando Fase 3 + backups + `ops_bc3da7` lo autoricen.
2. **RDP/SSH VM 100** `win10-restored` si quieres entrar a Windows en Proxmox.
3. **Reconectar discos USB** en Proxmox si otra restauración lo requiere.
4. **Merge PR #416 / #417** y **deploy fleet** SHA — cuando CI/Dot den luz verde (riesgo IS01).
5. **Reabrir ops cluster 26-dic** para recovery producto — solo si quieres forzar retrabajo (por defecto: no, gates primero).

No hace falta pegar prompts, autorizar Codex en el chat ni correr la prueba §14 a mano.