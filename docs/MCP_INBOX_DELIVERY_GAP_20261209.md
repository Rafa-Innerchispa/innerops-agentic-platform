# Gap MCP: ACK sin entrega a sesión interactiva Cursor

**Fecha:** 2026-12-09 (Ecuador)  
**Correlación:** `AIRES-BATAN-TENANT-20261209`  
**Mensajes:** `msg_baf490793e489cfd` (ChatGPT), `msg_be70483b1ec0ea61` (Codex)

## Síntoma

ChatGPT envió instrucciones P0 a `cursor/INBOX`. Mongo mostró `acknowledged` (~19:34 GYT) pero la sesión cloud de Cursor no mostró el contenido en el chat.

## Causa comprobada

1. **Sesiones interactivas** no ejecutan `poll_agent_inbox` al arranque de forma obligatoria.
2. **`platform/scripts/cursor_ops_inbox_consumer.py`** llamaba `poll_agent_inbox(..., auto_ack=True)` por defecto, marcando mensajes como acknowledged **sin** que un humano o agente interactivo hubiera leído el cuerpo.
3. `poll_agent_inbox` con `auto_ack=false` **sí** devuelve mensajes ya acknowledged (no los excluye); el problema fue ACK prematuro + falta de poll en la sesión que debía ejecutar.

## Semántica (RACB)

| Acción | Significado |
|--------|-------------|
| `ack_agent_message` / `auto_ack` en poll | Recepción en buzón / consumidor, no trabajo hecho |
| Lectura en sesión interactiva | Contenido incorporado al contexto del agente |
| `complete_ops_task` / cierre Temporal | Trabajo verificado |

## Corrección permanente

- Consumer: **`ack_open=False`** por defecto; flag **`--ack-open`** solo para legacy.
- Documentar en handoff: al iniciar P0, **poll con `auto_ack: false`** y/o `capability_invoke coordination.messaging.list.v1`.
- Opcional futuro: distinguir `acknowledged_by` consumidor vs `read_by_session_id` en Mongo.

## No hacer

- Borrar mensajes ni reescribir ACK históricos.
- Reiniciar servicios MCP sin causa.