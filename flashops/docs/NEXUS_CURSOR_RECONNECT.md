# Nexus + Cursor — reconectar (Windows)

Guía corta para cuando **Nexus Auto** deja de responder en chats **nuevos**, o incluso una sesión que **antes iba bien** deja de funcionar de repente. No sustituye el dashboard de Fireworks ni el soporte de Cursor; es el procedimiento que ya usamos en InnerOS FlashOps.

## Dónde están los `.bat` (rutas exactas en el repo)

Desde la raíz del clone de `innerops-agentic-platform`:

| Archivo | Ruta relativa |
|---------|----------------|
| Login Fireworks (navegador) | `flashops\scripts\nexus-login-owner.bat` |
| Enlazar Cursor (`nexus cursor`) | `flashops\scripts\nexus-cursor-connect.bat` |

Ejemplos en disco (ajusta solo la carpeta donde clonaste el repo):

```text
C:\Users\TU_NOMBRE\...\innerops-agentic-platform\flashops\scripts\nexus-login-owner.bat
C:\Users\TU_NOMBRE\...\innerops-agentic-platform\flashops\scripts\nexus-cursor-connect.bat
```

En GitHub (rama `main`):

- [nexus-login-owner.bat](https://github.com/Rafa-Innerchispa/innerops-agentic-platform/blob/main/flashops/scripts/nexus-login-owner.bat)
- [nexus-cursor-connect.bat](https://github.com/Rafa-Innerchispa/innerops-agentic-platform/blob/main/flashops/scripts/nexus-cursor-connect.bat)

**Requisito:** Git for Windows (los `.bat` llaman a `C:\Program Files\Git\bin\bash.exe`). El CLI `nexus` debe estar en `%USERPROFILE%\.local\bin` (PATH).

## Orden recomendado (hazlo con Cursor cerrado del todo)

1. **Salir de Cursor por completo** — ventanas y **icono en la bandeja** del sistema. Si Cursor sigue abierto, `nexus cursor` a menudo no aplica bien.
2. **`nexus-login-owner.bat`** — abre el navegador para Fireworks (`nexus login --browser`). Cierra cuando veas algo como “Signed in”. Hazlo aunque “ya hubieras entrado por link o Git”; la sesión del **harness** puede haber caducado aunque el chat viejo siguiera respondiendo un rato.
3. **`nexus-cursor-connect.bat`** — ejecuta `nexus cursor` y vuelve a abrir Cursor.
4. En el **selector de modelo**, elige **Nexus Auto** / `nexus/auto` (no confundir con el **Auto** genérico del router de Cursor). Si aparece el toggle **Nexus Desktop**, actívalo según el propio `.bat`.

## Mismos comandos sin `.bat` (Git Bash)

```bash
export PATH="$HOME/.local/bin:$PATH"
nexus login --browser
# Cursor cerrado:
nexus cursor
```

## Síntomas que encajan con “sesión vieja OK, chat nuevo no; luego todo muere”

- La **primera conversación** siguió un rato con un contexto ya establecido; un **chat nuevo** no replica el mismo canal hasta repetir login + `nexus cursor`.
- Caducidad de **token/sesión Fireworks** o actualización de **Cursor** que resetea la integración local (no siempre muestra un error claro de “sin cupo”).
- Modelo mal elegido: InnerOS en el servidor distingue `nexus/auto` y `nexus-auto` del nombre `auto` solo (política Cursor); en el IDE el síntoma suele ser “no responde” o cambio de modelo forzado.

**Cupo / créditos:** si tras los pasos de arriba sigue fallando, revisa en [Fireworks](https://fireworks.ai/) la cuenta usada en el login (el script owner apunta a flujo con `rafagye@gmail.com`) y límites de API; pero **reconectar sesión + harness** va antes que asumir falta de espacio.

## IDE vs Cloud Agent (una línea)

**Nexus + estos `.bat` aplican al Cursor instalado en tu PC.** Un agente en la nube (`cursor.com/agents/...`) usa el modelo que elija **esa** ejecución en la VM; no ejecuta estos scripts en tu Windows. Para trabajar desde el celular con el repo, usa Cloud Agent + GitHub; para Nexus Auto en escritorio, este documento.

## Si sigue roto

Anota el **texto exacto del error** (o captura), si falla en **chat nuevo**, **chat antiguo** o **ambos**, y si pasó justo después de **actualizar Cursor**. Eso separa harness, modelo y cuenta Fireworks.