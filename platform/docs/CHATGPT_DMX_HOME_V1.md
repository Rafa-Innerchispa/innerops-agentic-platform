# ChatGPT → luces DMX (pulpos, tachos, escenas)

## Qué tiene ChatGPT en `chatgpt_compact`

- **`dmx_status`** — motor local, escenas seguras, targets (`pulpos`, `tachos`, `beams`, …).
- **`dmx_set_scene`** — color o escena allowlisted; **no** hay control de canal/universo crudo.

Blackout: `route_mcp_tools(requested_profile='home')` → `dmx_blackout`, o OPS operacional Antigravity con escena en el objective.

## Pulpos ≠ nombre de escena

**`pulpos`** es un **target** (grupo de fixtures). Para “prender solo pulpos”:

```json
dmx_set_scene(color="magenta", target="pulpos", brightness=220)
```

Escenas con nombre: `rainbow`, `frenzy` (alias “locura total”), `amor y paz` (ámbar suave), etc. — ver `dmx_status.safe_scenes`.

## Si la API dice ok pero no ves luz

Eso fue el bug del handoff **2026-12-16** (`ops_a66b127e006a`, `ops_c9dee06652c0`): ACK ≠ físico. Comprobar:

- Motor: `inneros-dmx-engine` en Intel, `127.0.0.1:18796`
- Art-Net nodo `192.168.1.10`
- Owner confirma visualmente antes de `completed`

## OPS (sin repo)

> Autorizo a Antigravity: encender **pulpos en magenta** vía DMX. Sin GitHub. Escena/color en objective o `payload.scene_name`.

Ruta: AG-59 en `interactive_provider_bounded_executor` (lane device, no coding).