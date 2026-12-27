# Incidente de generación Wan — 2026-12-27

## Síntoma

La producción completa `prod_781288468d6d` (InnerSpark IS01 V2, scope `full`) quedó
`paused` en `VISUALS`, progreso 93 %, con 6 clips válidos y el clip `cap2 shot2`
sin terminar. La cola de Studio estaba vacía y el worker no podía avanzar.

## Causa raíz

1. **Lease GPU truncado a 30 minutos:** Studio solicitaba un lease Wan de hasta 7200 s
   y lo renovaba cada 25 s, pero `inneros_gpu_lease_router.py` tenía
   `INNEROS_GPU_ROUTER_MAX_TTL_SEC` por defecto en **1800 s** y limitaba la renovación
   a `acquired_at + 1800 s`.
2. El clip `IS01 · cap2 shot2` superó los 30 min (VAE decode con OOM y fallback a tiled VAE).
   Al expirar el lease, el watchdog liberó la GPU, restauró Qwen/vLLM y dejó el job Wan
   huérfano/cancelado. El primer intento `53a929e599167ab8be63218d` terminó en
   `RuntimeError: wan_timeout`; el segundo `6dcd4e3b6b5e46f1be5b69f5` quedó cancelado.
3. El Production Director conservaba `active_job_id` apuntando al job cancelado y
   `JOB_TIMEOUT` por defecto 1800 s; al reanudar podía resubmitir el mismo shot en vez
   de adoptar un job aún en ejecución.

Los avisos de ComfyUI sobre `kornia_rs` y `comfyui-workflow-templates` son de nodos
auxiliares no usados por el workflow Wan; no fueron la causa del bloqueo.

## Corrección aplicada

- `inneros_gpu_lease_router.py`: `MAX_TTL` por defecto **7200 s** (2 h), permitiendo
  leases Wan largos con renovación de Studio.
- `production_director.py`: `JOB_TIMEOUT` por defecto **7200 s** y lógica de resume que:
  - adopta un job `finished` sin relanzarlo;
  - espera un job `queued/running` sin duplicarlo;
  - solo reemplaza jobs `failed/cancelled`.
- Runtime canónico actualizado y servicios `inneros-gpu-lease-router.service` y
  `inneros-production-director.service` reiniciados.
- Commit en `Rafa-Innerchispa/innerops-agentic-platform` main: `a5a785b`
  (`fix(video): extend Wan GPU lease ceiling to 7200s and adopt in-flight clip on resume`).

## Estado tras el fix

- `prod_781288468d6d` reanudada con `action=resume` y `owner_approved=true`.
- Estado: `visuals`, progreso inicial ~19 %, job nuevo `9167b117f5822024829e1d12` en
  `generando_clip`.
- Lease router activo: `expires_at` ~2 h desde la adquisición (7168 s restantes),
  `active=true`.
- 6 clips válidos conservados; no se regeneraron.
- 72 shots totales planificados; el documental completo seguirá en background.

## Rollback

Revertir `a5a785b` en platform main, restaurar runtime canónico, reiniciar
`inneros-gpu-lease-router.service` e `inneros-production-director.service`.
No borrar clips ya generados ni la base de producciones.

---

## Addendum 2026-12-27 20:31 UTC — rendimiento, verdades medidas y estado

### Lo que se arregló y quedó en main

- `inneros-local-studio` main `84732ea`: lease GPU por lotes ("warm batch") para
  clipes Wan consecutivos, acquire idempotente con reintento ante ReadTimeout y
  timeout de arranque de Qwen leído dinámicamente.
- `innerops-agentic-platform` main `642cfd8`, `a43fa3b`, `b690bea`:
  router con `MAX_TTL=14400 s`, ventana de asentamiento VRAM de 10 s, release que
  no retiene el lease mientras Qwen termina de cargar; Production Director con
  lotes de 4 clips / 90 min máx., rotación y liberación garantizada; runner Wan
  restaurado a `VAEDecode` estándar.
- Runtime canónico y worktrees actualizados; servicios reiniciados.

### Evidencia real de la primera pasada (clip 3_4, job 3682b2b206f0cf94a8a595c7)

- `VAEDecodeTiled` con `temporal_size=64` (16 latentes) terminó en 493.9 s de
  prompt / 511.9 s de job, pero el MP4 salió **negro**: YAVG=16.0, YMAX=17 en
  los fotogramas 30/60/90/120. **Inválido, descartado.**
- Segunda prueba con `temporal_size=1024` (eje temporal completo, solo tiles
  espaciales 512/64): 435.4 s de prompt / 453.8 s de job, también **negro**
  (YAVG≈16, YMAX 17). **Inválido, descartado.**
- Se probó un nodo custom de liberación de modelos antes de la decodificación;
  bajo presión de memoria del host (swap casi lleno y otro proceso de restauración
  Mongo en el mismo nodo) ComfyUI quedó atascado moviendo pesos a CPU. Nodo
  eliminado de `custom_nodes`. No queda código experimentado activo.
- Conclusión: el VAE causal Wan 2.2 exige `VAEDecode` completo; el fallback tiled
  propio de ComfyUI es lento pero visualmente correcto. No se acepta un clip por
  velocidad si el contenido es negro.

### Estado operativo al escribir esto

- Producción `prod_781288468d6d`: 16/72 clips válidos conservados; clip 3_4 en
  regeneración con job `b0510585312092874027549d` (lease batch
  `creatorcore_batch_88468d6d_1798403420`, ComfyUI arriba en AMD 1.5).
- vLLM Qwen volvió a `healthy` tras el release asíncrono.
- La mejora de tiempo queda **condicionada** al coste real del decode completo de
  Wan 2.2 en la R9700. El warm batch elimina el intercambio de modelos por clip
  (Qwen/ComfyUI) y el arranque repetido de ComfyUI; no elimina el coste del VAE.
  Próximo paso honesto: medir este clip con VAEDecode y, si el fallback tiled se
  repite, valorar fp16-VAE/otra GPU o mantener calidad con tiempos largos.
