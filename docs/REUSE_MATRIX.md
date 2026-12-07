# REUSE_MATRIX — Gate P0 InnerOS (auditoría integral)

**OPS:** `ops_b52c8c841762` (Buildings Baires) + Commerce P0 · **Notion gate:** [Access One P0 — sección reutilización](https://app.notion.com/p/42acb2deeb0f8148b2c8dbfe38a9ba7a) (rev 2026-12-04).  
**Auditor:** Cursor · nodos **Intel ralphi-ia-ver-10** + paths AMD/Intel locales · **Plataforma rama:** `cursor/secure-commerce-payment-guardian-70b2` @ **`33afc4fc`** (matriz y bridge) · **Buildings rama:** `cursor/buildings-baires-delivery-20261203`.

**Alcance de inspección:** GitHub API (**83** repos `Rafa-Innerchispa` contados), workspaces bajo `/home/rlopez/inneros/inneros_core/workspaces/*` (51 dirs), `inneros_core/modules/*`, ramas Workforce OAuth fetch, Notion page fetch del proyecto P0. **No inspeccionado:** GitLab (MCP **signed out**), volumen completo de 83 árboles, todos los worktrees `.4`/`.5`, Drive federado Notion. **Regla:** ausencia en búsqueda ≠ inexistencia.

**Leyenda decisión:** `REUSE_DIRECT` · `REUSE_ADAPT` · `RECOVER` · `NEW_GAP` · `BLOCKED`

---

## Índice de capacidades

| # | Capacidad | Decisión |
|---|-----------|----------|
| 1 | Workforce OAuth / RBAC / entitlements TS | REUSE_ADAPT |
| 2 | Módulo entitlement `visitors` (implementación) | RECOVER |
| 3 | Access One Baires MVP | REUSE_ADAPT |
| 4 | Access One histórico (Torres Merced, OCR, panel) | RECOVER |
| 5 | Bellini piloto / INCOSERVI / SERVIFRAN | RECOVER (diseño) + REUSE_ADAPT (Bellini profile) |
| 6 | Tenant factory Bolt/BullTR | REUSE_DIRECT (platform registry) |
| 7 | Revenue Engine / CommerceOps | REUSE_ADAPT |
| 8 | Dinero / Finance Guardian | REUSE_ADAPT |
| 9 | Device Fabric / ADMS / ISAPI | REUSE_DIRECT |
| 10 | Physical Guardian | REUSE_DIRECT |
| 11 | GhostBridge | REUSE_ADAPT (read-only) |
| 12 | Service Operations | REUSE_ADAPT |
| 13 | Audit Fabric | REUSE_ADAPT |
| 14 | Notificaciones centralizadas | REUSE_ADAPT |
| 15 | CreatorCore / Local Studio | REUSE_DIRECT (assets/QA) |
| 16 | Vultr Provider / edge deploy | REUSE_DIRECT + BLOCKED API |
| 17 | Credential Broker / Owner Vault | REUSE_DIRECT |
| 18 | Buildings ↔ platform bridge | NEW_GAP → **cerrado** `inneros_buildings_bridge` |

---

## 1. Workforce auth & RBAC

| Campo | Detalle |
|-------|---------|
| **Repo / ruta / SHA** | `Rafa-Innerchispa/innerspark-workforce-ai` · rama `codex/oauth-rbac-security-20260830` · **`f9c4e4cdd67fdd6e04dffbd5d33baff531853b85`** (fetch gitlab 2026-12-04) · workspace local HEAD **`e1f6254`** |
| **Implementación** | `services/femar-mvp-core/src/lib/googleAuth.ts`, `sessionAuth.ts`, `entityEntitlements.ts`; tests homónimos `*.test.ts` |
| **Pruebas** | Local: **`jest: not found`** (sin `npm ci` en nodo auditor). Notion matriz seguridad cita 20 tests PASS históricos. **No re-ejecutadas aquí.** |
| **Dependencias** | Next.js, Firestore, cookies sesión, `INNEROS_SHELL_HOSTS` |
| **Compatibilidad** | REUSE_ADAPT → cookie/SSO → `PrincipalContext` platform; **no** copiar JWT demo Buildings |
| **Decisión** | **REUSE_ADAPT** |
| **Justificación NEW** | Ninguna para OAuth nuevo; Access One mantiene JWT demo hasta adaptador (`/api/sso/handoff`) |

---

## 2. Módulo `visitors` (entitlement)

| Campo | Detalle |
|-------|---------|
| **Repo / ruta / SHA** | Registry: `innerspark-workforce-ai/.../moduleInventory.ts` → `corePath` **`/home/rlopez/inneros/inneros_core/modules/visitors`** · `product_modules.py` registro `visitors` @ platform **`33afc4fc`** |
| **Implementación** | Directorio `modules/visitors/backend/` existe; **`backend/src/` vacío** en auditoría (solo `.venv`). Código productivo **no localizado** en path canónico. |
| **Pruebas** | Ninguna ejecutada (sin fuente aplicable local). |
| **Dependencias** | Inventario declara SQLite/Postgres module-local, auth module-local, aislamiento **partial** |
| **Compatibilidad** | **RECOVER** desde GitLab/worktree/backup; carril **Access One** (`inneros-buildings-access-one`) cubre dominio Buildings P0 |
| **Decisión** | **RECOVER** implementación VigilOS visitors; **REUSE_ADAPT** para Baires en repo Buildings |
| **Justificación NEW** | Visitas Baires en MVP Buildings no reexportan módulo legacy hasta merge de contratos |

---

## 3. Access One — Edificio Baires (MVP preservado)

| Campo | Detalle |
|-------|---------|
| **Repo / ruta / SHA** | `Rafa-Innerchispa/inneros-buildings-access-one` · `cursor/buildings-baires-delivery-20261203` · **`3ee3ebe`** (previo entrega cero) + fixes post-auditoría pendientes push |
| **Implementación** | FastAPI, SQLite v2, PWA multi-pantalla (MVP), GhostBridge correlator read-only, JWT demo |
| **Pruebas** | **`pytest` 9 passed** (2026-12-04, local) · CI GitHub Actions en repo (job test SUCCESS histórico Notion) |
| **Dependencias** | uvicorn, systemd user `inneros-access-one.service`, staging `accessone.innerchispa.us` (objetivo DNS) |
| **Compatibilidad** | Spec v1.0 Notion: **PARTIAL** — faltan verticales completas, SSO, offline durable, Plus contrato |
| **Decisión** | **REUSE_ADAPT** — preservar PR #1 |
| **Justificación NEW** | Solo brechas dominio (módulos UI, edge outbox, MFA); **no** segundo repo |

---

## 4. Torres de la Merced / Access One histórico

| Campo | Detalle |
|-------|---------|
| **Fuentes** | Notion [Torres Merced](https://app.notion.com/p/808903dd12aa4ccdade6a97c89619428), presentación Access One, OCR/MRZ, panel local |
| **Código** | `platform/services/swarm_os/scripts/seed_hackathon_demo.py` — seeds SYNTHETIC únicamente |
| **Pruebas** | N/A producto |
| **Decisión** | **RECOVER** specs; **no** base código Buildings |

---

## 5. Bellini / INCOSERVI / SERVIFRAN

| Campo | Detalle |
|-------|---------|
| **Bellini** | GitHub `bellini-i-ii` pushed 2026-10-14 · `product_modules.TENANTS['bellini']` + `device_fabric` · `test_product_modules.py` |
| **INCOSERVI / SERVIFRAN** | Notion páginas diseño; **sin repo GitHub verificado** en pasada · GitLab **no consultado** (auth) |
| **Pruebas** | Bellini: routing en **9 passed** product_modules suite (incl. bridge) |
| **Decisión** | **REUSE_ADAPT** Bellini; **RECOVER** INCOSERVI/SERVIFRAN requisitos desde Notion/GitLab |

---

## 6. Tenant factory (Bolt/BullTR)

| Campo | Detalle |
|-------|---------|
| **Repo / ruta / SHA** | `platform/inneros_core_runtime/product_modules.py`, `tenant_reconciliation.py`, `tenants/*/tenant.yaml` · **`33afc4fc`** |
| **Implementación** | Registry módulos/tenants/sites; Mandato Resilience Core (Notion) — panel maestro en carril Bolt/BullTR **fuera** de Buildings |
| **Pruebas** | `test_product_modules.py` + `test_buildings_bridge.py` — **10 passed** (2026-12-04 local) |
| **Decisión** | **REUSE_DIRECT** — no segundo factory |
| **Justificación NEW** | `inneros_buildings_bridge.launch_context` expone launch sin duplicar registry |

---

## 7. Revenue Engine / CommerceOps

| Campo | Detalle |
|-------|---------|
| **Repo / SHA** | `platform/inneros_commerce/*` · PR #341 · **`33afc4fc`** |
| **Implementación** | Catálogo, Payment Guardian, Stripe sandbox, provisioning → `product_modules` |
| **Pruebas** | **39 passed** commerce suite local; CI **2/2 success** en `33afc4fc` |
| **Decisión** | **REUSE_ADAPT** (motor acotado ops_4828c5a160b5) |

---

## 8. Finance / Dinero

| Campo | Detalle |
|-------|---------|
| **Canónico platform** | `inneros_commerce/finance_engine.py` |
| **Histórico** | workspace `30x-agentic-finance-guardian` |
| **Pruebas** | Incluidas en commerce suite |
| **Decisión** | **REUSE_ADAPT** Decimal engine en commerce |

---

## 9. Device Fabric / ADMS / ISAPI

| Campo | Detalle |
|-------|---------|
| **Repo / SHA** | `platform/inneros_core_runtime/device_fabric.py` · main platform |
| **Implementación** | Inventario Dahua/ONVIF/RTSP, Bellini cloud |
| **Pruebas** | Gate platform (no re-run completo AG-60 en esta pasada) |
| **Decisión** | **REUSE_DIRECT** — ZKTeco **BLOCKED** hasta validación sitio |

---

## 10. Physical Guardian

| Repo | `Rafa-Innerchispa/inneros-physical-guardian` (main 2026-09-29) |
| **Decisión** | **REUSE_DIRECT** |

---

## 11. GhostBridge

| Repo / SHA | `ghostbridge-kiroween-2026` main (2026-12-04) · uso MIT read-only en Buildings |
| **Pruebas** | Upstream Node/Python tests en repo MIT |
| **Decisión** | **REUSE_ADAPT** — sin actuadores |

---

## 12. Service Operations

| Repo | `innerops-service-ops` · `platform/inneros_core_runtime/notifications/whatsapp_service_ops.py` |
| **Decisión** | **REUSE_ADAPT** — mantenimiento/tickets candidato, no integrado Buildings aún |

---

## 13. Audit Fabric

| Repo / SHA | `platform/inneros_core_runtime/audit_fabric.py` · `test_audit_fabric.py` (ejecutar solo vía gate mirror pytest; shadow stdlib `platform` local) |
| **Decisión** | **REUSE_ADAPT** — commerce `guardian_audit` SQLite es frontera local; centralizar hooks después |

---

## 14. Notificaciones

| Ruta | `platform/inneros_core_runtime/notifications/owner_notification_router.py`, `smtp2go_service.py` |
| **Estado** | Owner/ops router; **no** bandeja multi-tenant residentes lista |
| **Decisión** | **REUSE_ADAPT** — Buildings mantiene `notifications` SQLite demo hasta adaptador |

---

## 15. CreatorCore / Local Studio

| Repos | `inneros-local-studio` (2026-12-04), Notion CreatorCore recovery |
| **Decisión** | **REUSE_DIRECT** assets/QA; SKU commerce → Web Factory |

---

## 16. Vultr / conectividad

| Repo | `inneros-vultr-agent-rush` v0.6.2 congelado · `vultr_cloud_provider.py` |
| **Estado** | API **401 IP** (Notion) — **BLOCKED** deploy cloud verificado |
| **Decisión** | **REUSE_DIRECT** código; staging LAN / `accessone.innerchispa.us` planificado |

---

## 17. Credential Broker

| Ruta | `owner_vault.py`, `inneros_commerce.credentials.OwnerVaultCredentialBroker` |
| **Decisión** | **REUSE_DIRECT** |

---

## 18. Buildings ↔ Platform bridge (brecha cerrada)

| Ruta | `platform/inneros_buildings_bridge/launch_context.py` |
| **Pruebas** | `test_buildings_bridge.py` — **1 passed** |
| **Decisión** | **NEW_GAP** cerrado en sesión auditoría |

---

## Brechas verificadas → trabajo inmediato post-matriz

| Brecha | Acción | Estado |
|--------|--------|--------|
| `list_tenants` IDOR (catálogo global) | Restringir no-admin a su `tenant_id` | **Implementado** Buildings |
| SSO Workforce | `/api/sso/handoff` + adaptador platform | **PARTIAL** |
| Módulos spec v1.0 (UI/ops completas) | Desarrollo producto por vertical | **NEW_GAP** (orden maestra) |
| `visitors` corePath vacío | RECOVER fuente GitLab/worktree | **RECOVER** |
| Workforce jest | `npm ci` + jest en AMD | **RECOVER** |
| INCOSERVI/SERVIFRAN código | Inventario GitLab | **BLOCKED** MCP auth |
| Mongo entitlements commerce | SQLite + mirror opcional | **REUSE_ADAPT** hecho |
| DNS `accessone.innerchispa.us` | Cloudflare tunnel | **BLOCKED** owner infra |

---

## Pruebas reproducidas (2026-12-04, Intel)

```bash
# Platform (desde platform/tests/)
PYTHONPATH=.../platform python -m pytest test_product_modules.py test_commerce_entitlements.py test_buildings_bridge.py -q --import-mode=importlib --noconftest
# → 10 passed

# Buildings (repo inneros-buildings-access-one)
pytest -q
# → 9 passed (pre fix tenants); +1 tras list_tenants scope
```

---

## Repos GitHub inventariados (muestra P0)

`innerops-agentic-platform`, `inneros-buildings-access-one`, `innerspark-workforce-ai`, `ghostbridge-kiroween-2026`, `inneros-physical-guardian`, `innerops-service-ops`, `bellini-i-ii`, `inneros-vultr-agent-rush`, `infralens-ocr-amd`, `inneros-local-studio`, … (**83** total cuenta API).

---

*Siguiente desarrollo: misma OPS `ops_b52c8c841762`, verticales Notion spec §C, sin duplicar filas REUSE_DIRECT anteriores.*