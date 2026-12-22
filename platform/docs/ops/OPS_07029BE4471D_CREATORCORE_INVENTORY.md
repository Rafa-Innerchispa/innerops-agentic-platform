# OPS ops_07029be4471d — P4 parcial: inventario vivo CreatorCore Local Studio

## Resultado

Se verificó contra la API viva del CreatorCore Local Studio existente (`http://127.0.0.1:8767`, enlace privado `https://studio-privado.creatorcore.ai`) sin reinstalar ni reiniciar el runtime creativo.

Servicio: `ok=true`, `review_mode=private_only`, `publish_allowed=false`, renderer listo. Voces reportadas: Qwen3-TTS, Chatterbox, XTTS v2, Kokoro y Piper. ComfyUI Intel operativo con RealVisXL_V5.0 y SDXL Turbo; RTX 3060, VRAM libre ~0.65 GB al momento de la medición, sin trabajos activos/en cola. No se lanzaron jobs pesados ni se cambió la asignación GPU.

## Siete capacidades comprobadas (solo lectura)

| Capacidad | Respuesta viva |
|---|---|
| Storyboard | `ok=true`; 5 storyboards existentes; `GET /api/storyboards` |
| Animation 3D | `ok=true`; plantillas `earth_orbit_network`, `decentralized_network`, `neural_tokens`, `data_architecture`, `alife_ecosystem` |
| GPU Profile | `ok=true`; perfil activo `automatic`, no bloqueado, 5 perfiles soportados; AMD vLLM reportado OK; no se cambió perfil |
| Storage | `ok=true`; inventario y preflight 1 GB disponibles; directorios CreatorCore inventariados |
| Documentary | `ok=true`; 15 etapas y 1 proyecto existente |
| Voice Compare | `ok=true`; 6 muestras registradas; motores de voz reportados listos |
| Assets | `ok=true`; 8 marcas y 5 estilos, incluyendo `creatorcore`, `innerchispa`, `pc_doctor`, `innerspark` |

Otras sondas: `/api/director/capabilities` OK (perfiles de calidad, subtítulos, voces, plantillas 3D, transiciones); `/api/dev/models` OK con proveedor por defecto `qwen_amd_local` y 9 modelos. `/api/motion/capabilities` respondió `ok=false` porque el ComfyUI/LTX de AMD rechazó conexión; no se forzó GPU ni se interrumpió vLLM.

Evidencia versionada: `platform/var/evidence/ops_07029be4471d_creatorcore_capabilities_validation.json`.

## Alcance

**P4 parcial:** inventario y disponibilidad real de las siete capacidades en la API existente. Falta ejecutar generación de un asset gráfico real con CreatorCore, incorporarlo a una aplicación de prueba (Prueba D), validar exports/plantillas de marca y probar el flujo end-to-end desde el chat de Development Studio. No se publicó nada ni se descargaron modelos.
