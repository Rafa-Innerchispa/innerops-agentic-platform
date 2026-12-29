# Configurar una vez — Cursor, Codex y Antigravity (esta PC)

**Idea:** Igual que pegar en `GEMINI.md`, cada IDE tiene un sitio donde **lee instrucciones en cada chat** sin que tú repitas el manifiesto. La memoria del trabajo sigue en **InnerOS (Mongo)**, no en el texto pegado.

## Bloque corto (el mismo para los tres)

```text
InnerOS: MCP Small, estado vivo y memoria universal. No uses el historial del chat.
Si hay orden con nombre corto (OPS-…), retómala; si no, create_ops_task.
Autorizo la sesión para ejecutar y reintentar en la misma orden. Sin cloud ni deploy sin permiso.
Mandar tareas: docs/INNEROS_MANDAR_TAREAS_OWNER.md
```

---

## Cursor — **ya automatizado** en este repo

| Qué | Dónde |
|-----|--------|
| Regla siempre activa | `.cursor/rules/inneros-context-bootstrap.mdc` (`alwaysApply: true`) |
| Entrada agentes | `AGENTS.md` en la raíz |

**Qué haces tú:** abre este proyecto en Cursor → chat nuevo → solo tu encargo (`InnerOS: tarea nueva …`). **No pegues** el bloque si trabajas aquí.

**Si usas Cursor en otro carpeta:** una vez en **Cursor → Settings → Rules → User Rules**, pega el bloque corto (vale para todos los proyectos).

---

## Codex — **AGENTS.md** + opcional perfil

| Qué | Dónde |
|-----|--------|
| Automático al abrir **este repo** | `AGENTS.md` (Codex CLI lo lee como en OpenAI) |
| Detalle | `docs/CODEX_INNEROS_BOOTSTRAP.md` |

**Una vez (global):** en la app Codex, si existe **Custom instructions / Project instructions**, pega el bloque corto + “repo canónico: innerops-agentic-platform”.

**MCP InnerOS:** debe estar en `~/.codex/config.toml` (servidor Intel :8102) como ya tienes para otros MCP.

---

## Antigravity (Gemini) — **instructions / GEMINI**

En tu PC Antigravity usa sobre todo:

- `C:\Users\hrlg\.gemini\antigravity\mcp\inneros-continuity\instructions.md` (MCP continuidad)

**Una vez:** abre ese archivo y **añade al inicio** el bloque corto de arriba (no borres lo que ya hay del RUNBOOK).

Si creas `C:\Users\hrlg\.gemini\GEMINI.md` (o la ruta que indique Google), pega el mismo bloque — ver `docs/GEMINI_INNEROS_BOOTSTRAP.md`.

**Cada chat nuevo:** solo `InnerOS: <tu tarea>`.

---

## ChatGPT (por si acaso)

Instrucciones del **GPT / proyecto** → bloque corto una vez. Mismo MCP Small.

---

## ¿Recuerdan “para siempre”?

| Sí (persistente) | No (cada chat nuevo) |
|------------------|----------------------|
| Reglas Cursor / GEMINI.md / instructions Codex | El hilo del chat |
| `AGENTS.md` en el repo | |
| Mongo + nombre corto OPS-… | |

Pegar el bloque **cada chat** también funciona; configurar **una vez** evita repetir.

---

## Comprobar

1. **Cursor** (este repo): chat nuevo, escribe “¿qué dice AGENTS paso 0?” — debe citar bootstrap sin que pegues nada.
2. **Antigravity:** chat nuevo, “InnerOS: estado vivo” — debe llamar MCP sin pegar bloque (si instructions.md actualizado).
3. **Codex** en este repo: debe leer `AGENTS.md` al iniciar.

Script opcional Intel: `platform/scripts/_intel_owner_ops_inbox_summary.py` (lista tareas con nombre corto).