# Cómo mandar tareas sin memorizar ops_ ni carriles

**Para Rafael** — dic 2026. Guarda este doc o el enlace en Notion START HERE.

## Idea en una frase

Tú describes **qué quieres** (“Antigravity, arregla el video del IS01”). El agente con MCP crea la **orden en Mongo**, te devuelve un **nombre corto** (ej. `OPS-CAPACIDAD-INTEL`) para Alexa y owner-ops. El `ops_a1b2c3…` es solo **índice técnico**; puedes ignorarlo si tienes el nombre corto o el título.

## Carriles (no los tienes que decir)

| Si hablas de… | El sistema etiqueta… |
|---------------|----------------------|
| Coordinación, MCP, servidores, pruebas | A |
| Video, IS01, GPU, YouTube | B |
| Tienda, Stripe, clientes | C |
| ERP, Contífico, Proxmox, contabilidad | D |

**Tú no dices “carril B”.** Dices el tema; ChatGPT/Cursor asignan el carril en `create_ops_task`.

## Qué pegar en un **chat nuevo** (cualquier agente)

Bloque **corto** (sustituye el manifiesto largo):

```text
InnerOS: conecta MCP Small, lee estado vivo y memoria universal.
No dependas del historial. Si ya hay orden abierta con mi nombre corto, retómala; si no, crea una nueva con create_ops_task.
Autorizo esta sesión para ejecutar y reintentar dentro de la misma orden. Sin gasto cloud ni deploy sin pedirlo.
```

Luego escribe **solo el encargo**, por ejemplo:

```text
Antigravity: quiero que revises el plano 18 del documental IS01 y dejes evidencia sin tocar producción.
```

## Qué pegar para **tarea nueva** (sin chat universal)

```text
InnerOS — tarea nueva.
<objectivo en una o dos frases>
Asigna a <antigravity|codex|cursor|chatgpt|meta|muse> si tiene sentido.
Autorizo una vez; reintentos OK en la misma orden. No deploy ni merge sin permiso.
```

El agente debe responder con algo como: **“Orden registrada: OPS-ALGO-CORTO”** (human_task_id) y el índice `ops_…` opcional.

## Cómo **seguir** una tarea sin ops_

Di el **nombre corto** o el **título**:

```text
InnerOS: retoma OPS-CAPACIDAD-INTEL
```

o

```text
InnerOS: retoma la tarea de capacidad Intel y relevo AMD
```

MCP resuelve a la `ops_*` correcta.

## Dónde **revisar** (sin chat)

- **PWA:** http://100.94.99.12:8244/owner-ops/ (busca por título o nombre corto)
- **Alexa:** habla del “nombre corto”, no del ops_
- **Script Intel (agentes):** `platform/scripts/_intel_owner_ops_inbox_summary.py`

## Qué está **pendiente de verdad** (ignora pruebas COHERENCE/CERT)

Ruido de laboratorio (puedes ignorar en owner-ops): títulos `[coherence-handoff]`, `[provider_canary]`, `readonly-canary`.

| Nombre corto | Qué es | Quién |
|--------------|--------|--------|
| **OPS-CAPACIDAD-INTEL** | P0 relevo AMD / no saturar Intel | Cursor |
| **INNEROS-READINESS-CARRIL-MIGRAR** | ERP a Proxmox .3 (plan, no USB aún) | Codex |
| **TEMPORAL-ORPHAN-RECONCILE-P0-TEMPORAL** | Cerrar bien Temporal (criterios originales) | Cursor / verificación |

El resto abierto ahora mismo son en su mayoría **canarios de prueba** de las matrices de ayer.

## Antigravity solo con Google / Gemini

1. Una vez: copia el bloque “chat nuevo” a **GEMINI.md** (ver [GEMINI_INNEROS_BOOTSTRAP.md](GEMINI_INNEROS_BOOTSTRAP.md)).
2. Cada día: **InnerOS:** + lo que quieras, como siempre.
3. Antigravity usa el mismo Mongo que Cursor; no necesitas otro sistema.

## ChatGPT

Mismo bloque “chat nuevo” en instrucciones del proyecto. Luego mandas tareas en lenguaje natural; ChatGPT crea la orden y te dice el nombre corto.

## Cursor

**No pegues nada** si la regla del repo está activa: abre chat y di **InnerOS: retoma OPS-…** o **InnerOS: tarea nueva …**.

También vale, en este mismo chat o por WhatsApp:

```text
Mándale a Muse que revise el binding y deje evidencia.
Mándale a Codex el ERP.
Mándale a Antigravity el plano 18.
```

Muse = la suscripción de Meta que ya pagas (misma figura que Cursor/Codex/Antigravity). InnerOS deja la `ops_*` en `awaiting_meta_claim` y el buzón `meta`; no es un IDE más para sentarte.

## Enlaces

- Arranque técnico completo: [INNEROS_CHAT_ARRANQUE_UNIVERSAL.md](INNEROS_CHAT_ARRANQUE_UNIVERSAL.md)
- Prompts tarjetas: [INNEROS_OWNER_PROMPTS.md](INNEROS_OWNER_PROMPTS.md)
- Glosario: [INNEROS_GLOSARIO_OWNER.md](INNEROS_GLOSARIO_OWNER.md)