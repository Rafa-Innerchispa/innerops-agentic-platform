# ChatGPT → luces DMX (capacidad creativa, sin OPS)

## Modelo mental

No son “tareas de coding”: son **tools MCP** que hablan con el motor DMX en Intel (`inneros-dmx-engine`).  
Hay **tres modos**, de más simple a más creativo:

| Modo | Tool | Ejemplo |
|------|------|---------|
| Color en un grupo | `dmx_set_scene` | `color="magenta", target="pulpos", brightness=220` |
| Efecto continuo (runner) | `dmx_set_scene` | `scene="rainbow"` o `frenzy`, `police`, `fire`, `chill_lounge`, `oceano_tranquilidad` |
| Escena guardada (guion) | `dmx_set_scene` | `scene="selva_alien_demo"` (ver `dmx_status.dynamic_scenes`) |
| **Inventar algo nuevo** | **`dmx_compose_scene`** | `prompt="pulpos verde lima locos, luego tachos magenta, después océano tranquilo"` |

También puedes pasar el mismo texto en `dmx_set_scene(prompt="...")`.

## Librería que ya existe (no hace falta OPS)

1. **Colores** — español + HEX `#rrggbb` (`dmx_status.safe_colors`, `hex_colors_ok`).
2. **Targets** — `pulpos`, `tachos`, `beams`, `bola_disco`, varios tachos por zona, `todas`.
3. **Efectos runner** — `dmx_status.runner_effects` (arcoíris, fiesta, policía, fuego, chill, océano…).
4. **Escenas compuestas** — archivo `scenes.json` en el motor (ej. `duendes_ciudad_esmeralda`, `infierno_infernal`, `selva_alien_demo`). Aparecen en `dmx_status.dynamic_scenes` con etiqueta legible.
5. **Compositor NL** — `/api/scenes/compose` en el motor: traduce tu idea a un guion **acotado** (máx. ~3 min, sin canales raw), lo guarda con un nombre `snake_case` y lo reproduce.

## Límites (a propósito)

- No hay “DMX canal 1 al 512”: evita estrobos peligrosos y romper fixtures.
- Un efecto inventado es un **script de pasos** (color por grupo, trozos de efectos runner), no código arbitrario en fixtures.
- Si la API responde `ok` y no ves luz, el problema es **Art-Net / cableado**, no ChatGPT.

## Blackout

Perfil `home` vía `route_mcp_tools(requested_profile='home')` → `dmx_blackout`.

## OPS

Solo si quieres **auditoría formal** (duración 300 s, WhatsApp, Temporal). Para jugar con luces, usa las tools de arriba.