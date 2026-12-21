# Vultr atlas backup — network checklist

`atlas-cloud-runtime-backup` pulls an encrypted slice from `root@45.32.171.62`. When SSH times out:

1. Vultr panel: instance running, firewall allows **your homelab egress IP** on port 22.
2. On Intel: `ssh -F /dev/null -i ~/.config/ambient-guardian/cloud-core/backup_pull_ed25519 root@45.32.171.62`
3. Until restored, hourly jobs use **local Mongo slice** → `RalphiIA_Backups/InnerOS_Cloud_Core/` (fallback in `atlas_cloud_runtime_backup.py`).

Core OPS Mongo still copies every 2h via `inneros-mongo-coordination-backup.timer`.

## Vultr cuenta / costo (solo lectura, dic 2026)

| Recurso | Estado observado | Uso para backup MCP |
|---------|------------------|----------------------|
| **Instancia atlas** `45.32.171.62` | SSH timeout desde homelab (firewall/egress) | Candidata a tercer backend compact; hoy backup por `atlas_cloud_runtime_backup.py` |
| **API Vultr Compute** (`vultr_cloud_provider`) | `401 Unauthorized IP` — añadir IP salida homelab en panel Vultr | Listar instancias, balance, créditos de cuenta |
| **Vultr Serverless Inference** | OK vault; **~USD 250 crédito promocional**; gasto acumulado bajo (~0.002 USD en prueba) | Inferencia cloud + RAG; **no** sustituye MCP Small en casa |

**Evitar sorpresas de factura:** usar `vultr_inference_status()` (tope de prueba ~5 USD en código), `dry_run=True` en `cloud_deploy_*`, y no crear VMs nuevas sin `cloud_deploy_plan` + aprobación owner. Créditos promocionales de inferencia **caducan** — revisar panel; instancia fija si existe puede tener **cargo mensual** aparte del pool de inferencia.

Próximo paso cloud: backend gateway `inneros_compact_vultr` + misma OAuth resource + `MONGO_URI` hacia Intel (véase `MCP_HA_INTEL_AMD.md`).

## ¿Qué cabe en Vultr sin subir la factura mensual? (dic 2026)

**Resumen:** con **el mismo VM que ya pagas**, el diseño InnerOS es **tercer anillo** (entrada MCP compacta + commerce/egress + backups), **no** clonar Intel entero (Mongo grande + Temporal + inferencia + todos los agentes) en esa única línea de factura.

| Componente | ¿En Vultr sin cargo nuevo? | Notas |
|------------|----------------------------|--------|
| **Inferencia (LLM)** | No en el precio del VM | **Vultr Serverless Inference** es producto aparte (créditos promocionales; luego pay-per-use). Inferencia “de verdad” sigue **local** (AMD/Intel Ollama/vLLM). |
| **VM Compute (atlas ~45.32.171.62)** | Ya es el cargo mensual fijo | RAM/disco del plan limitan lo que puedes instalar **en el disco de esa VM**. |
| **MongoDB “Managed Database” Vultr** | **Sí, factura aparte** | No viene incluido en el VPS. Si quieres Mongo en cloud administrado, es **otra suscripción** (GB + backup). |
| **Mongo en el mismo VPS** | Sin línea nueva, pero compite por disco/RAM | Backup medido de homelab ~**1.3 GB** comprimido; vivo + índices + crecimiento suelen ser **varios GB**. Un VPS pequeño se queda corto para Mongo **completo** + Temporal + logs. |
| **Temporal** | Posible en VM, pesado | Worker + historial; en práctica hoy vive en **Intel**; cloud sería réplica reducida o solo cliente hacia casa. |
| **MCP coordinación (compact)** | **Sí, encaja en el plan actual** | Perfil acotado (`chatgpt_compact`), OAuth igual, **`MONGO_URI` → Intel** por VPN/Tailscale (ver `MCP_HA_INTEL_AMD.md`). |
| **Contable / agentes básicos** | Parcial | Lógica ligera y colas sí; **no** toda la flota AG ni render/GPU. |
| **Ancho de banda** | Incluido generoso en el plan, con techo | Cada TB tiene límite en el plan; si Vultr habla con Mongo en casa **todo el día**, el tráfico puede crecer. Diseño: **pocas lecturas/escrituras** en compact, backups comprimidos off-peak. |

### Modelo recomendado (sin aumentar pagos)

1. **Casa (Intel + AMD):** verdad — Mongo, Temporal, runtime completo, agentes, inferencia local.  
2. **Vultr (lo que ya pagas):** commerce/Caddy si aplica, puente API, **MCP compact de respaldo**, snapshots/backup cifrados.  
3. **Mongo en Vultr Managed:** solo si apruebas **línea de factura nueva** (réplica/DR), no asumir que “viene con el VPS”.  
4. **Inferencia Vultr:** opcional y **aparte**; no mezclar con “¿cabe mi coordinación en el VM?”.

### Si la casa cae, ¿el cliente se entera?

- Con tercer anillo MCP + Telegram/ntfy ya montados: **ChatGPT y owner pueden seguir en modo degradado** (lectura OPS, mensajes, commerce edge).  
- **Sin réplica de Mongo en cloud:** no hay paridad total hasta que vuelva Intel o exista réplica pagada.  
- Eso es coherente con **no subir la factura**: alta disponibilidad “invisible” total cuesta disco/DB/segundo nodo; el repo prioriza **degradación elegante** primero.