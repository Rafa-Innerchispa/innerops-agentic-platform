# Windows — Antigravity, Cursor, Codex, Meta (sin instalar “Gemini” aparte)

## ¿Qué es GEMINI.md? (no es instalar Gemini)

**Antigravity** es un IDE de Google que por dentro usa el modelo Gemini.  
El archivo **`GEMINI.md`** son **instrucciones fijas** que Antigravity lee al abrir chat/CLI — como las reglas de Cursor.

No instalas otra app “Gemini”. Solo copias un texto corto a una carpeta.

## Copiar GEMINI.md en Windows (Antigravity)

1. Abre el Explorador y ve a tu carpeta de usuario: `C:\Users\TU_NOMBRE\`
2. Crea la carpeta `.gemini` si no existe.
3. Copia desde el repo el archivo  
   `docs\GEMINI_INNEROS_BOOTSTRAP.md`  
   a  
   `C:\Users\TU_NOMBRE\.gemini\GEMINI.md`

En PowerShell (ajusta la ruta del repo):

```powershell
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.gemini"
Copy-Item -Force "RUTA_AL_REPO\docs\GEMINI_INNEROS_BOOTSTRAP.md" "$env:USERPROFILE\.gemini\GEMINI.md"
```

## MCP InnerOS (coordinación)

En cada IDE, configura el servidor MCP de InnerOS apuntando a tu Intel:

`http://192.168.1.4:8102` (o la URL que uses con Tailscale)

Sin MCP, el IDE **no** puede llamar `inneros_resume_ops_task` y volverás a pegar contexto a mano.

## ¿Qué significa “probar la frase”?

Es una **prueba de humo**:

1. Chat **nuevo** en Antigravity (sin historial).
2. Comprueba que MCP InnerOS está **verde/conectado**.
3. Escribe solo:

   `InnerOS: recupera y ejecuta la tarea ops_XXXX. Local First.`

4. Si funciona, el agente **llama MCP** y te muestra pasos / contexto — sin que pegues el chat viejo.

Si no llama MCP, falta GEMINI.md o la conexión MCP.

## Cursor / Codex en Windows

- Abre el **mismo repo** clonado: ya trae `.cursor/rules/inneros-context-bootstrap.mdc`.
- Codex: lee `docs/CODEX_INNEROS_BOOTSTRAP.md` y `AGENTS.md`.
- Meta: `docs/META_INNEROS_BOOTSTRAP.md`.