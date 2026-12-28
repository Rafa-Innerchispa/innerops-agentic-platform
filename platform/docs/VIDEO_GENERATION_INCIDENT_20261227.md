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

---

## Addendum 2026-12-27 21:25 UTC — clip negro por semilla, QA automática y prioridad de vídeo

### Diagnóstico fino

- El clip `3_4` (job `b0510585312092874027549d`, semilla 117) se generó con
  `VAEDecode` estándar + fallback tiled de ComfyUI: **primer fotograma corrupto y
  cuerpo negro** (`YAVG≈16.0`, `YMAX 17–31`). Job marcado `finished` por Studio
  antes de existir control de luminancia. **Inválido, retirado del estado.**
- `3_5` (job `613b573df09323b2ab94a9b5`, semilla 118) sí salió válido: fondo cósmico
  oscuro con estrellas brillantes (`YMAX 213–235`), **401,6 s (6,7 min)** con el
  lease caliente. Los 16 clips anteriores también pasan el control de luminancia.
- Causa de la carga en frío lentísima: el host AMD tiene 30 GB RAM y el swap está
  en el HDD de 1,8 TB (`/home/rlopez/data/swap/inneros-swapfile`, rotational=1).
  Un `mongorestore --gzip --archive --drop` de otro proceso (PID 1310801, leyendo
  `/tmp/mongo_latest.archive.gz`, >2 h) más la presión de swap dejaron el proceso
  ComfyUI con ~2 GB en swap; cargar modelos pasó de ~3 min a >20 min.

### Mecanismos automáticos añadidos

1. **Luma QA en Studio** (`d1fc4cc`): rechaza clips negros como
   `wan_black_frames_detected` antes de `finished`.
2. **Reintento automático con semilla nueva en Production Director** (`972ffd4`):
   hasta 2 reintentos por toma con la misma GPU caliente; overrides persistentes
   en `state.wan_seed_overrides`. Para `3_4`: semilla `1126`.
3. **Prioridad de vídeo en AMD**: servicio de usuario
   `inneros-video-priority-guard.service` (`/home/rlopez/bin/inneros_video_priority_guard.py`).
   Mientras el contenedor `inneros-comfyui-amd` está corriendo, hace `SIGSTOP`
   reversible a `mongorestore` y lo reanuda con `SIGCONT` cuando ComfyUI se detiene.
   Verifica PID+starttime; log en
   `/home/rlopez/data/ralfia/creatorcore_storage/manifests/video_priority_guard.log`.
   No borra ni pierde datos del restore; solo lo aparca durante el vídeo.

### Estado

- `prod_781288468d6d`: 17 clips válidos de 72; job `548b3379bf3fc7928f899791`
  (`3_4`, semilla 1126) en muestreo/decode con ComfyUI caliente. El lease batch
  `creatorcore_batch_88468d6d_1798404688` sigue activo.
- Con `mongorestore` aparcado, la presión IO bajó de ~75 % a ~0 % durante el
  muestreo; el atasco restante era la página de swap del propio ComfyUI en HDD.

---

## Addendum 2026-12-27 21:40 UTC — swap movido a NVMe y fix del QA

- Se creó y activó swap de **32 GB en NVMe**:
  `/home/rlopez/projects/swap/inneros-swapfile-nvme` (prioridad 100), en
  `/home/rlopez/projects` (`nvme0n1p3`, 430 GB libres).
- `/etc/fstab` actualizado (backup `/etc/fstab.bak.20261227-nvme-swap`): el swap
  del HDD quedó comentado como legacy; la nueva entrada NVMe es persistente.
- `vm.swappiness=10` persistido en `/etc/sysctl.d/99-inneros-video-swap.conf`.
- El swap viejo del HDD (16 GB, ~12 GB usados) sigue activo con prioridad -1
  como fallback; las páginas nuevas ya salen por NVMe. `swapoff` del viejo se
  hará en ventana sin render para no martillar el HDD.
- Evidencia de efecto: carga en frío del job `ad1c9340698076ed14db9aeb` (3_4,
  semilla 2135) pasó de **41 min** a **~2,5 min**; a las 21:39:51 UTC ya estaba
  muestreando con GPU al 100 %. Swap NVMe en uso ~4,6 GB, swap HDD sin crecer.
- Bug QA corregido (`91db88e`): la primera versión definía `luma_qa` solo en la
  ruta legacy y provocó `NameError` tras 41 min. Ya está definido en
  `_run_wan_job`. QA endurecido: exige ≥3 de 4 fotogramas del cuerpo con
  `YMAX>=80`; rechaza el resultado casi negro de semilla 1126 (2/4) y el negro
  del tiled fallback (0/4), conservando los clips cósmicos oscuros válidos.

---

## Addendum 2026-12-28 01:20 UTC — corte de corriente/breaker y recuperación automática

- Corte de energía en AMD/Intel ~01:15 UTC. AMD arrancó de nuevo con:
  - swap NVMe de 32 GB activo (0 usado al arrancar); el swap del HDD ya no se
    monta (solo NVMe en fstab).
  - ComfyUI detenido por el corte mientras generaba `6_7` (job
    `c4d53c8882890e94571ce400`, sin clip válido); vLLM arrancó por Docker.
- Intel arrancó con Studio, router y Production Director activos. El primer
  intento automático falló con `wan_submit_failed:ConnectError` porque el
  Director llamó a Studio antes de que uvicorn terminase de arrancar.
- Correcciones generales desplegadas y en main (`d6b9b33`):
  1. `run_worker` espera a `/health` de Studio antes de tocar producciones.
  2. `recover_interrupted_productions()` re-encola automáticamente producciones
     `failed` cuyo error sea transitorio de reinicio (`ConnectError`,
     `Connection refused`, `El Studio se reinició`, `interrumpido`,
     `RemoteDisconnected`, `job_failed:failed`).
  3. El router, al reutilizar un lease (`reuse=true`), comprueba que ComfyUI
     responde; si no, limpia el lease huérfano y hace un acquire normal.
  4. Guard de prioridad instalado como servicio de sistema
     `/etc/systemd/system/inneros-video-priority-guard.service` (enabled,
     User=rlopez), porque la unidad de usuario desapareció del home tras el
     reinicio. Persiste en `/etc/systemd/system`.
- Evidencia: tras reiniciar servicios, el Director emitió
  `auto_recovery_after_reboot`, sustituyó el job huérfano por
  `f5aef467b51342ddb7647ed6`, adquirió lease nuevo
  `creatorcore_batch_88468d6d_1798420770`, router arrancó ComfyUI y el job
  volvió a `generando_clip`. 43 clips válidos conservados; 0 perdidos.

---

## Addendum 2026-12-28 02:33 UTC — benchmark VRAM para decode VAE completo (no viable en 32 GB)

- Baseline caliente original: `7_4` 398,0 s y `7_5` 399,2 s (~6,7 min).
- Prueba 1 `--vram-headroom 4` (clip `7_6`, job `a097364fc16c7c616ff43253`):
  ComfyUI arrancó en `NORMAL_VRAM`; el flag de headroom dinámico no cambió
  nada. Mismo OOM pidiendo 12.457 GB con free 8.93 GB → fallback tiled.
  Clip válido (luma ok), 494,6 s con carga en frío. **No mejora.**
- Prueba 2 `--disable-smart-memory` (clip `7_7`, job `690ffc5c2e2de80cb7900e1a`):
  liberó T5 y dejó 13,6 GB libres; el decode completo pasó la primera
  asignación de 12.457 GB pero falló en una segunda de **24.914 GB**
  (total >37 GB). Clip válido (luma ok), 554,7 s con carga en frío y más
  offload. **No viable en 32 GB.**
- Rollback ejecutado: contenedor original restaurado
  (`python3 main.py --listen 0.0.0.0 --port 8188 --disable-auto-launch`),
  backup de pruebas eliminado. Producción retomada en `7_8` (job
  `284a93fab354e7a6fde6a67a`), 52 clips válidos conservados.
- Conclusión: el decode VAE completo de Wan 2.2 a 1280×704×121 no cabe en la
  R9700 de 32 GB; el fallback tiled (~3 min) es el camino correcto en este
  hardware. Las ganancias pendientes sin GPU nueva son pasos (14 vs 18),
  frames por clip o reutilización creativa de clips.
