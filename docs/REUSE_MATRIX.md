# REUSE_MATRIX — Gate P0 InnerOS (auditoría 2026-12-04)

Evidencia generada en nodos Intel **ralphi-ia-ver-10** y workspaces locales AMD/Intel. Cumple la sección **«Gate P0 de reutilización antes de ampliar desarrollo»** (Notion Baires P0, rev 2026-12-04 ~10:55 GYT). No sustituye certificación de producción.

**Regla:** reutilizar → adaptar → recuperar → solo entonces desarrollar. **Buildings Access One MVP** se preserva; no duplicar auth/tenant/CRM canónicos.

---

## Resumen ejecutivo

| Área | Decisión dominante | Acción inmediata |
|------|-------------------|------------------|
| Auth OAuth/RBAC Workforce | **Reutilizar** rama `codex/oauth-rbac-security-20260830` | No reimplementar JWT en Buildings; planear gateway/handoff |
| Entitlements `visitors` | **Reutilizar** módulo `inneros_core/modules/visitors` + registry TS | Registrar en `product_modules`; Baires usa repo dedicado |
| Access One Baires | **Adaptar** MVP `inneros-buildings-access-one` | Mantener PR #1; no nuevo repo |
| Commerce / Payment Guardian | **Adaptar** nuevo `inneros_commerce` en platform | Integrar vault + `product_modules` (hecho en PR #341) |
| Tenant factory | **Reutilizar** `product_modules.py` + `tenant_reconciliation.py` | Extender perfiles; no segundo factory |
| Device Fabric / ADMS | **Reutilizar** `device_fabric.py` | Bellini/Baires edge vía AG-60, no drivers nuevos |
| GhostBridge correlator | **Reutilizar** repo MIT + read-only en Access One | Sin actuadores |
| Datafast/Payphone | **BLOQUEADO** | Interfaces disabled hasta contrato |
| Torres de la Merced histórico | **No reutilizar** como producto | Solo seeds hackathon SwarmOS |

---

## Matriz detallada

### 1. Workforce auth & RBAC

| Campo | Valor |
|-------|--------|
| **Repo / ruta / SHA** | Local: `inneros/inneros_core/workspaces/innerspark-workforce-ai` HEAD `e1f6254`; remoto rama `codex/oauth-rbac-security-20260830` → **`f9c4e4cdd67fdd6e04dffbd5d33baff531853b85`** |
| **Implementación** | `services/femar-mvp-core/src/lib/googleAuth.ts`, `sessionAuth.ts`, `entityEntitlements.ts` |
| **Pruebas** | `googleAuth.test.ts`, `sessionAuth.test.ts`, `entityEntitlements.test.ts` (jest en repo; **no ejecutado** en esta pasada — `jest` no instalado en workspace) |
| **Dependencias** | Next.js app, cookies sesión, Firestore users |
| **Compatibilidad** | **Adaptar** para InnerOS portal: handoff cookie → `PrincipalContext` en platform |
| **Decisión** | **Reutilizar** OAuth/RBAC; Buildings **no** copia estos archivos |
| **Justificación dev nuevo** | Ninguna para auth Buildings; JWT local en Access One es **staging demo** hasta SSO |

### 2. Módulo `visitors` (entitlement id)

| Campo | Valor |
|-------|--------|
| **Repo / ruta / SHA** | Inventario canónico: `moduleInventory.ts` → `corePath` **`/home/rlopez/inneros/inneros_core/modules/visitors`**; entitlement en `entityEntitlements.ts` (`ModuleId 'visitors'`) |
| **Implementación** | Módulo VigilOS Visitors (garita); separado de Physical Guardian completo |
| **Pruebas** | No corridas en esta pasada (sin pytest/jest verificado en `modules/visitors`) |
| **Dependencias** | Module-local SQLite/Postgres según inventario |
| **Compatibilidad** | **Partial** — tenant isolation `partial`; Bellini piloto alineado a `product_modules` tenant `bellini` |
| **Decisión** | **Reutilizar** para clientes VigilOS; **Access One** (`inneros-buildings-access-one`) es carril Buildings P0 separado |
| **Justificación dev nuevo** | Dominio visitas Baires vive en Access One repo por contrato Edificio; converger vía `product_modules.access_one` |

### 3. Access One — Edificio Baires (MVP)

| Campo | Valor |
|-------|--------|
| **Repo / ruta / SHA** | `Rafa-Innerchispa/inneros-buildings-access-one` rama `cursor/buildings-baires-delivery-20261203` → **`4d15e5af`** (AMD deploy verificado sesión previa) |
| **Implementación** | FastAPI + SQLite v2, PWA, Payment N/A; auth JWT demo SYNTHETIC |
| **Pruebas** | `pytest` **7 passed** (2026-12-04) |
| **Dependencias** | uvicorn, Tailscale Serve HTTPS |
| **Compatibilidad** | Migración SQLite v1→v2; no sustituye Workforce SSO aún |
| **Decisión** | **Preservar y adaptar** — corregir móvil/HTTPS hecho; merge tras gates |
| **Justificación dev nuevo** | Solo gaps spec v1.0 (offline IndexedDB, tenant factory hook) |

### 4. Torres de la Merced (histórico)

| Campo | Valor |
|-------|--------|
| **Repo / ruta / SHA** | `innerops-agentic-platform` `platform/services/swarm_os/scripts/seed_hackathon_demo.py` (demo datos) |
| **Implementación** | Seeds Mongo demo PoE/switch — **no** Access One productivo |
| **Pruebas** | Hackathon band — no producto |
| **Decisión** | **No reutilizar** como base Buildings |
| **Justificación** | Evitar confundir demo jurado con Baires P0 |

### 5. Bellini piloto visitantes / INCOSERVI / SERVIFRAN

| Campo | Valor |
|-------|--------|
| **Bellini** | `product_modules.TENANTS['bellini']` + `device_fabric` Reyee/Ruijie; workspace `bellini-i-ii` **no presente** en path estándar (missing HEAD) |
| **INCOSERVI / SERVIFRAN** | Referencias en Notion DB08; **sin repo dedicado verificado** en workspace AMD/Intel en esta pasada |
| **Decisión** | **Reutilizar** `bellini` tenant profile; INCOSERVI/SERVIFRAN → **recuperar** ramas GitLab bajo coordinación |
| **Pruebas** | `test_product_modules.py` cubre Bellini sites |

### 6. Tenant factory (Bolt/BullTR)

| Campo | Valor |
|-------|--------|
| **Repo / ruta / SHA** | `platform/inneros_core_runtime/product_modules.py` (merge f39aac8b+); `tenant_reconciliation.py`; `tenants/*/tenant.yaml` en platform root |
| **Implementación** | Registry módulos + perfiles tenant/site; reconciliación Mongo read-only |
| **Pruebas** | `test_product_modules.py` — **ejecutar en CI gate** |
| **Decisión** | **Reutilizar** — añadidos `access_one`, `commerce_ops`, `visitors`, tenants `innerchispa`, `baires` en esta sesión |
| **Justificación dev nuevo** | No segundo factory BullTR; persistencia entitlements post-pago vía `inneros_commerce.provisioning` |

### 7. Revenue Engine / CommerceOps

| Campo | Valor |
|-------|--------|
| **Repo / ruta / SHA** | `innerops-agentic-platform` PR **#341** → `278e919e` + fix CI posterior |
| **Implementación** | `platform/inneros_commerce/*` (catálogo, guardian, Stripe sandbox, finance Decimal) |
| **Pruebas** | **28 passed** commerce + **2** provisioning (local 2026-12-04) |
| **Dependencias** | `stripe` SDK, Owner Vault opcional |
| **Decisión** | **Adaptar** (nuevo código acotado, no duplica CRM/Swarm) |
| **Justificación** | Orden P0 requería motor real tras `ops_4828c5a160b5` fallido |

### 8. Dinero / Finance Guardian

| Campo | Valor |
|-------|--------|
| **Repo / ruta / SHA** | Workspace `30x-agentic-finance-guardian` HEAD local; prototipo Notion ZIP histórico |
| **Implementación canónica platform** | `inneros_commerce/finance_engine.py` |
| **Pruebas** | 12 tests finance engine + 24 referencia histórica (no re-ejecutada en finance-guardian workspace) |
| **Decisión** | **Adaptar** motor Decimal en Commerce; **recuperar** UI finance-guardian cuando grant disponible |

### 9. Device Fabric / ADMS / ISAPI

| Campo | Valor |
|-------|--------|
| **Repo / ruta / SHA** | `platform/inneros_core_runtime/device_fabric.py` (main platform) |
| **Implementación** | Dahua/ONVIF/RTSP discovery; Bellini cloud inventory |
| **Pruebas** | Tests AG-60 / network audit en platform (no re-run completo) |
| **Decisión** | **Reutilizar** directamente |

### 10. Physical Guardian

| Campo | Valor |
|-------|--------|
| **Repo** | `Rafa-Innerchispa/inneros-physical-guardian` (referenciado en `product_modules`) |
| **Decisión** | **Reutilizar** — no duplicar motor en platform |

### 11. GhostBridge

| Campo | Valor |
|-------|--------|
| **Repo / SHA** | `ghostbridge-kiroween-2026` workspace **`b617894`** |
| **Uso** | Correlador read-only en Access One; MIT público |
| **Decisión** | **Reutilizar** |

### 12. Service Operations

| Campo | Valor |
|-------|--------|
| **Repo / SHA** | `innerops-service-ops` **`9eaab2a`**; `whatsapp_service_ops` en platform |
| **Decisión** | **Reutilizar** para alertas owner; no duplicar en commerce |

### 13. Audit Fabric

| Campo | Valor |
|-------|--------|
| **Implementación** | Documentado ops panorama — dry_run, prod OFF; guardian audit SQLite en commerce |
| **Decisión** | **Adaptar** — commerce escribe `guardian_audit`; integrar Audit Fabric central después |

### 14. Notificaciones centralizadas

| Campo | Valor |
|-------|--------|
| **Implementación** | `smtp2go_service.py`, Owner notify, MCP ports 8101/8102 |
| **Pruebas** | `test_owner_vault_bridge.py`, whatsapp service ops tests |
| **Decisión** | **Reutilizar** — commerce no envía email real en staging |

### 15. CreatorCore / Local Studio

| Campo | Valor |
|-------|--------|
| **Implementación** | Workspaces separados (`creatorcore-website`, `inneros-local-studio`); **no mezclar** con Commerce carril |
| **Decisión** | **Reutilizar** vía contrato comercial SKU → Web Factory |

### 16. Vultr Provider / conectividad

| Campo | Valor |
|-------|--------|
| **Implementación** | `vultr_cloud_provider.py`, `cloud_provider_fabric.py`; tests `test_vultr_cloud_provider.py` |
| **Estado** | API 401 IP no autorizada (Notion) — **BLOQUEADO** deploy cloud |
| **Decisión** | **Reutilizar** código; staging LAN/Tailscale |

### 17. Credential Broker

| Campo | Valor |
|-------|--------|
| **Implementación** | `owner_vault.py` + `OwnerVaultCredentialBroker` en commerce (esta sesión) |
| **Decisión** | **Reutilizar** |

---

## Brechas verificadas → desarrollo en esta sesión (post-auditoría)

1. **CI** `critical-runtime-contracts`: línea continuation `compileall` corregida.
2. **`product_modules`**: registros `access_one`, `commerce_ops`, `visitors`; tenants `innerchispa`, `baires`.
3. **`inneros_commerce.provisioning`**: handoff post-pago a `resolve_module_launch`.
4. **Owner Vault** en Stripe broker (fallback env).

## Próximo (orden maestra, sin duplicar)

- SSO Buildings ↔ Workforce OAuth (adaptador, no reescritura).
- Mongo entitlements persistentes post-pago.
- INCOSERVI/SERVIFRAN: inventario GitLab con SHA.
- Ejecutar `jest` Workforce auth en AMD con `npm ci` una vez.
- Datafast/Payphone: habilitar adaptadores tras PDF técnico.

---

*Auditor: Cursor Cloud Agent · OPS `ops_4828c5a160b5` / commerce P0 · Rama `cursor/secure-commerce-payment-guardian-70b2`*