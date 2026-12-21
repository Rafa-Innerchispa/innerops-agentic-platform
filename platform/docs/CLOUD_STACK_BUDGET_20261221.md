# Cloud stack — presupuesto +$5 y continuidad (2026-12-21)

## Evaluación actual (Miami `inneros-cloud-core`)

| Métrica | Valor medido | Lectura |
|---------|--------------|---------|
| RAM | 4 GB ( ~1.4 GB used, ~2.4 GB available con cache) | **Cuello #1** bajo picos (Access One + gateway + ~40 services). |
| Disco | 75 GB, **~20 GB used (27%)** | **No** es el límite hoy. |
| CPU | ~36 % media panel | **#2** en picos. |
| Costo VM | **~$17.98/mes** | Base del stack Vultr. |

## Recomendación +~$5/mes (aprovechar sin derroche)

| Acción | Costo extra | Beneficio |
|--------|-------------|-----------|
| **Resize Vultr → 2 vCPU / 8 GB RAM** (mismo disco 80 GB) | **~$5–7/mes** (ver `scripts/_vultr_plan_8gb_hint.py`) | Access One + gateway + MCP compact estables; margen para tenants sin OOM. |
| **MongoDB Atlas M0** (free tier) o **Firestore** (GCP free tier) | **$0** al inicio | OPS/dossier/tenant **alcanzables si cae LAN**; Miami MCP apunta aquí, no solo `192.168.1.4`. |
| **GCS bucket `inneros-continuity-pcdoctor`** | centavos | Snapshot JSON OPS abiertas + dossiers (`cloud_ops_continuity_export.py`). |
| **Second Brain API** en **Cloud Run** existente | pay-per-use dentro de GCP actual | No compite por RAM de Miami; Bolt → Run → Nexus. |

**No contratar aún:** Vultr Managed Database (línea nueva >$5), segundo VM, inferencia extra sin tope.

## Prioridad de servicios en Miami (4→8 GB)

1. **Access One + commerce/Caddy** (revenue / clientes).  
2. **Gateway iVision** (mínimo para clientes Bellini/tenant).  
3. **MCP compact Vultr** (coordinación Cursor/Antigravity con URI cloud).  
4. **Second Brain estático/BFF ligero** solo si no cabe en Cloud Run.  
5. **Inferencia en el VM** — evitar; Nexus / serverless inference.

## Tenants (Access One + Second Brain + notificaciones)

- Mismo modelo `product_modules.TENANTS`: `tenant_id`, `storage_namespace`, sitios.  
- **Notificaciones:** topic ntfy/Telegram con prefijo `tenant_id` (ya soportado por diseño lifecycle).  
- **Réplica:** datos por tenant en **Atlas/Firestore**, no otro Mongo completo por cliente en Miami.

## Resize Vultr (owner)

1. Panel → `inneros-cloud-core` → Upgrade → **8 GB RAM** (2 vCPU).  
2. Ventana de reinicio ~1 min; IP **45.32.171.62** se mantiene.  
3. O: `python3 scripts/_vultr_plan_8gb_hint.py` en Intel y `cloud_deploy_plan` con aprobación.

## Continuidad si cae casa

| Job | Dónde |
|-----|--------|
| `cloud_ops_continuity_export.py` | Intel cron → GCS `LATEST.json` |
| Trabajo Cursor/Antigravity | MCP Miami + Git + GCS LATEST |
| Access One | Sigue en Miami |

## Futuro (cuando facturen más clientes)

- Atlas M10 o Firestore con reglas por tenant.  
- Segundo anillo GCP (`inneros` Cloud Run) como primary API.  
- Bright Data / Nexus con **cuota por tenant** (`paid_api_guard`).