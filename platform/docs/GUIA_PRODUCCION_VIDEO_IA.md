# Guía de producción de vídeo IA — CreatorCore / InnerSpark

**Versión:** 2026-12-28
**Ámbito:** cualquier producción nueva de CreatorCore Production Director (no solo IS01).
**Objetivo:** producir vídeos con calidad YouTube en la infraestructura local disponible, sin créditos externos, con recuperación automática y tiempos predecibles.

---

## 1. Infraestructura y reparto de trabajo

| Nodo | Hardware | Papel |
|---|---|---|
| Intel 1.4 | RTX 3060 12 GB, 30 GB RAM | Studio API (:8767), Production Director, narración Kokoro, edición/FFmpeg, QA, artefactos, router GPU (:8799) |
| AMD 1.5 | Radeon AI PRO R9700 32 GB, 30 GB RAM | Wan 2.2 TI2V-5B FP16 en ComfyUI ROCm (:8188), bajo lease exclusivo on-demand |
| Swap AMD | 32 GB en NVMe (`/home/rlopez/projects/swap/inneros-swapfile-nvme`, prio 100) | Evita el swap lento del HDD. El swap del HDD queda como legacy/fallback |
| Guard AMD | `inneros-video-priority-guard.service` (sistema, enabled) | Mientras ComfyUI está activo hace SIGSTOP a `mongorestore` y lo reanuda al parar |
| Tercer servidor | Proxmox 64 GB sin GPU | Debe alojar servicios de control (Mongo, n8n, etc.) para liberar RAM en AMD |

Reglas de hardware:
- El **swap y los modelos activos deben estar en NVMe/SSD**, nunca en el HDD (`/home/rlopez/data` es un WD de 1,8 TB mecánico).
- El HDD sirve para backups/archivo, no para swap ni para almacenamiento activo de clips.
- Cambiar el breaker antes de tiradas largas: el sistema se recupera de cortes, pero se pierde el clip en vuelo.

---

## 2. Flujo de una producción (`studio.production.v1`)

Etapas durables:

1. `VALIDATING` — preflight de Studio, GPU, voces, edición, capítulos.
2. `PLANNING` — plan de shots (por defecto clips de 5,04 s; 121 frames a 24 fps).
3. `NARRATION` — Kokoro (`kokoro:em_alex`, speed 1.05, pause 180 ms) + cues alineados.
4. `VISUALS` — clips Wan 2.2 en AMD con lease caliente por lotes.
5. `ASSEMBLY` — FFmpeg: une clips, transiciones, narración, música, logo y **subtítulos desde los cues**.
6. `QUALITY_CHECK` — valida MP4 final, pistas, duración y SRT.
7. `EXPORT` — registra MP4, SRT, manifiesto, proyecto editable y paquete fuente.
8. `PRIVATE_REVIEW` — entrega privada; **no publica automáticamente**.

Importante:
- Los clips de `VISUALS` son **visuales crudos, sin voz y sin subtítulos**. Los subtítulos y la voz llegan en `ASSEMBLY`.
- No publicar sin aprobación.

---

## 3. Rendimiento de referencia (R9700 32 GB, 2026-12-28)

Clip caliente estándar `alto` (1280×704, 121 frames, 24 fps, 18 pasos, cfg 5, shift 8):

| Fase | Tiempo aprox. |
|---|---:|
| Carga en frío (solo primera del lote; con swap NVMe) | ~2,5 min |
| Muestreo Wan 18 pasos (~10,8 s/paso) | ~3:05 |
| Decode VAE (fallback tiled de ComfyUI, correcto) | ~3:00–3:20 |
| **Total clip caliente** | **~400 s (6,7 min)** |

- Lote caliente por defecto: **8 clips** (`INNEROS_PRODUCTION_LEASE_BATCH_CLIPS=8`).
- La carga en frío se amortiza entre 8 clips (~19 s/clip).
- Clip en frío aislado: ~9,5 min (carga + muestreo + decode).
- Histórico antes de las mejoras: media ~30 min/clip (hasta 90 min por fallbacks y leases caducados).

---

## 4. Lo que NO hay que volver a intentar en 32 GB

1. **`VAEDecodeTiled` como nodo del workflow Wan 2.2**: produjo frames negros/corruptos
   (`YAVG≈16`, `YMAX 17–31`). El runner debe usar **`VAEDecode` estándar**; si hay OOM,
   ComfyUI hace su propio fallback tiled, lento pero visualmente correcto.
2. **Nodos custom para descargar modelos antes del VAE** (`InnerOSUnloadModels`): bajo
   presión de memoria se quedaron atascados moviendo pesos a CPU. Eliminados.
3. **`--vram-headroom N` en ComfyUI**: con `NORMAL_VRAM` no tiene efecto (solo DynamicVRAM).
4. **`--disable-smart-memory` para decode completo**: libera más VRAM, pero el decode
   completo de Wan 2.2 pide 12,46 GB + 24,91 GB (>37 GB) y sigue haciendo fallback;
   además añade offload y tarda más (554,7 s frente a ~400 s).
5. **`--fp16-vae`**: no recomendado sin validación estricta; ComfyUI avisa de riesgo de
   imágenes negras y no hay evidencia de que quepa el pico completo.

Conclusión: el fallback tiled (~3 min) es el camino correcto en la R9700 de 32 GB.

---

## 5. Control de calidad automático

- Cada clip Wan pasa por `_clip_luma_qa` antes de marcarse `finished`.
- Se muestrean fotogramas 0/30/60/90/120 con `ffmpeg signalstats`.
- Regla: **al menos 3 de los 4 fotogramas del cuerpo deben tener `YMAX >= 80`**.
  - Clip negro corrupto: 0/4 → rechazado (`wan_black_frames_detected`).
  - Resultado casi negro no utilizable (semilla 1126): 2/4 → rechazado.
  - Escenas cósmicas oscuras válidas: `YMAX > 200` → aceptadas.
- Si un clip falla por QA, el Production Director mantiene el lease caliente y reintenta la
  misma toma hasta **2 veces** con semilla nueva determinista
  (`+1009 * intento`), guardada en `state.wan_seed_overrides`.
- Si se agotan los reintentos, la producción pasa a `failed` con error explícito; no se
  queda colgada ni acepta clips negros.
- El MP4 final tiene QA adicional en `QUALITY_CHECK` (duración, pistas, SRT).
- Recomendación humana: generar/contact-sheet por capítulo (6–8 fotogramas por clip) para
  revisar coherencia visual antes de publicar.

---

## 6. Opciones para acelerar sin GPU nueva

Ordenadas por relación beneficio/riesgo:

| Opción | Ahorro estimado | Riesgo / coste | Estado |
|---|---:|---|---|
| **Bajar 18 → 14 pasos** | ~40 s/clip (~10 %) | Bajo; requiere A/B de calidad | Pendiente de probar |
| Bajar a 12 pasos | ~60 s/clip (~15 %) | Medio; pérdida de detalle fino | Experimental |
| **Reducir 121 → 97 frames** (4,04 s) | ~80 s/clip (~20 %) | Clips más cortos; ajustar montaje/ritmo | Pendiente de probar |
| Reducir a 81 frames (3,4 s) | ~130 s/clip (~33 %) | Más cortes o más tomas | Experimental |
| **Reutilizar clips base por capítulo** | 40–60 % menos clips | Menor variedad visual; variar con zoom/paneo/recorte/color/transiciones | Recomendado para guiones nuevos |
| Bajar resolución y reescalar (1024×576/960×544) | 30–40 % | Pérdida de detalle real; solo borradores/relleno | No para tomas heroicas |
| Modelo híbrido (Wan 2.2 heroicas + LTX/Wan pequeño relleno) | 20–40 % | Peor consistencia entre tomas | Experimental |
| Caché de clips por prompt+params+seed | Hasta 100 % en tomas repetidas | Solo si se repiten prompts entre vídeos | Idea prioritaria |
| Lote caliente 8 → 10 | ~10–15 s/clip | Poco margen frente al máximo de 90 min/lote | Marginal |
| fp8/GGUF/tuning de atención en ROCm | Incierto 10–20 % | Experimental en gfx1201 | Solo con benchmark |

**Estrategia práctica sin hardware nuevo:**
1. Hacer A/B de 14 pasos en un clip; si pasa QA visual, aplicar a toda la producción siguiente.
2. Si el guion lo permite, usar 97 frames.
3. Diseñar los capítulos con 3–4 clips únicos reutilizados con movimiento/recortes en lugar de 8 clips idénticos.
4. Usar preset `borrador` para iterar y `alto` para la versión final.

---

## 7. Presets Wan disponibles

| Preset | Resolución | Frames | FPS | Pasos | Uso |
|---|---|---:|---:|---:|---|
| `borrador` | 960×544 | 81 | 24 | 12 | Iteración rápida de guion/encuadre |
| `alto` | 1280×704 | 121 | 24 | 18 | **Calidad comercial por defecto** |
| `maximo` | 1280×704 | 121 | 24 | 24 | Más detalle, más tiempo |
| `cinematico` | 1280×704 | 133 | 24 | 18 | 5,54 s/clip, movimiento más fluido |

No mezclar pasos/presets distintos dentro de una misma producción si se busca calidad homogénea.

---

## 8. Roadmap de hardware

- **Segunda GPU de 32 GB**: duplica throughput real con router multi-GPU y dos workers
  (un lease por GPU). Es la solución limpia.
- **GPU de 16 GB**: no puede tener T5 (10,8 GB) + difusión (9,5 GB) + VAE a la vez; sirve
  como auxiliar para T5, upscaling, LTX/Wan pequeño, Whisper u otras tareas. Podría correr
  Wan con offload secuencial, más lento, pero en paralelo a la R9700.
- **RAM 64 GB en AMD**: no acelera el clip caliente, pero elimina swap/contención y hace
  más cómodas las cargas en frío y la convivencia con otros servicios.
- **Tercer servidor Proxmox 64 GB**: mover Mongo, n8n y servicios de control fuera de AMD.

---

## 9. Operación y recuperación

### Servicios núcleo
- Intel: `inneros-local-studio.service`, `inneros-gpu-lease-router.service`,
  `inneros-production-director.service`, `inneros-studio-delivery.service`,
  `inneros-mcp-router-gateway.service`.
- AMD: `inneros-video-priority-guard.service` (sistema), contenedores
  `inneros-vllm-qwen3-coder-30b-awq` (residente cuando no hay vídeo) y
  `inneros-comfyui-amd` (solo durante lease de vídeo).

### Preflight antes de lanzar una producción
```bash
# AMD
ssh ralfiia-amd "swapon --show; systemctl is-active inneros-video-priority-guard.service; free -h"
# Intel
ssh ralphiia "systemctl --user is-active inneros-local-studio.service inneros-gpu-lease-router.service inneros-production-director.service; curl -s http://127.0.0.1:8799/status"
```
Comprobar que el swap NVMe está activo (prio 100), guard activo y router sin lease ajeno.

### Lanzar / reanudar
- Producción completa vía `studio.production.v1` (`create` → `start`; `retry`/`resume` si aplica).
- El worker es durable: guarda estado tras cada clip; no regenera clips válidos.
- No reiniciar Studio/Director/ComfyUI durante un clip activo salvo mantenimiento.

### Caída de corriente / reinicio
- El Director espera a `/health` de Studio y re-encola automáticamente producciones `failed`
  por errores transitorios (`ConnectError`, `Connection refused`, `El Studio se reinició`,
  `interrumpido`, `RemoteDisconnected`).
- Studio marca jobs `running/queued` huérfanos como `failed/interrumpido` al reiniciar.
- El router valida que ComfyUI responde antes de reutilizar un lease caliente; si no,
  limpia el lease huérfano y hace acquire normal.
- El clip en vuelo durante el corte se pierde y se regenera; los clips ya cerrados se conservan.

### Mantenimiento
- `swapoff` del antiguo swap del HDD solo en ventana sin render (lee ~12 GB del HDD).
- No ejecutar `mongorestore`/restauraciones pesadas en AMD durante vídeo; el guard las aparca.
- Cambios de flags de ComfyUI: usar `platform/deploy/amd/recreate_comfyui_vram.sh` con
  rollback y solo con el contenedor parado.

---

## 10. Checklist rápida para el próximo vídeo

1. Definir capítulos, guion y prompts; evitar prompts duplicados salvo reutilización deliberada.
2. Decidir preset/duraciones; mantener consistencia en toda la producción.
3. Comprobar preflight (NVMe swap, guard, router, breaker).
4. Lanzar producción; seguir `state.wan_jobs`, eventos `wan_black_retry` y `luma_qa`.
5. Al terminar `VISUALS`, revisar que `ASSEMBLY` generó MP4 + SRT y que `QUALITY_CHECK` pasó.
6. Revisar contact sheet/MP4 final antes de aprobar publicación.
7. Si se experimenta con 14 pasos/97 frames, hacerlo primero en un clip A/B y documentar resultados.

---

## 11. Plan de optimización para IS03 (tercera pasada)

Objetivo: reducir tiempo de producción, mejorar naturalidad de voz y eliminar transiciones visibles.

1. **Visuales híbridos (medir antes de lanzar):**
   - Animar una sola vez los 30 keyframes con Wan I2V (14 pasos) y reutilizarlos con recortes, zooms, paneos, velocidades y transiciones distintas.
   - Completar la línea de tiempo con keyframes animados con Ken Burns/FFmpeg donde el movimiento 3D no aporte valor.
   - Objetivo de tiempo: ~3–3,5 h por documental de 6 min en lugar de ~6,5 h.
   - Medir: tiempo de muestreo, decode, carga en frío y tiempo total por clip; comparar 14 vs 12 pasos en un clip A/B.
2. **Voz natural:**
   - A/B local de `qwen3_tts` (clonación con referencias locales), `chatterbox` y `kokoro:em_alex`.
   - Sintetizar por párrafos completos con pausas 0–40 ms, normalizar loudness y aplicar crossfades de audio; evitar cortes entre frases.
3. **Transiciones invisibles:**
   - Usar crossfades reales solo si la duración total con solapes cubre la narración; para ello usar clips de 5,54 s (133 frames) o más shots.
   - Evitar que el fallback automático tenga que convertir a `cut`.
4. **Cierre y CTA:**
   - Tarjeta final con logo InnerChispa, “Síguenos para más contenido”, `www.innerspark.live` y redes cuando se confirmen.
   - Avisos suaves durante el vídeo sin recuadros.
5. **Control de calidad:** contact sheet por capítulo y revisión antes del render completo.
