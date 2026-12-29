# InnerOS — Turno de GPU entre chat y video (AMD R9700)

Estado: **operativo desde 2026-12-15**.
Nodos: AMD `100.72.153.124` (LAN `192.168.1.5`) · Intel `100.94.99.12` (LAN `192.168.1.4`).
Acceso remoto: Tailscale. Ambas IPs `100.x` funcionan desde fuera de la oficina.

---

## 1. El problema que resuelve

La Radeon AI PRO R9700 tiene **34.2 GB de VRAM**. vLLM con Qwen3-Coder-30B-AWQ
reserva **31.4 GB** (92%) al arrancar. Un modelo de difusión de video necesita
entre 12 y 24 GB. **No caben juntos.** No es una limitación de configuración:
son 32 GB de silicio.

Hasta ahora eso significaba elegir: o el 30B para agentes, o video. El
mecanismo que sigue permite **turnar la GPU** sin apagar nada a mano y sin
dejar el sistema sin inferencia mientras se genera video.

## 2. Arquitectura del turno

```
                        ┌──────────────────────────────┐
                        │  gpu_switch.py (nodo AMD)    │
                        │  modos: chat | video | idle  │
                        └───────────┬──────────────────┘
                                    │
              ┌─────────────────────┼─────────────────────┐
              ▼                     ▼                     ▼
      ┌───────────────┐     ┌───────────────┐     ┌───────────────┐
      │  chat (vLLM)  │     │  video        │     │  idle         │
      │  30B · :8000  │     │  ComfyUI :8188│     │  0 GB VRAM    │
      │  31.4 GB VRAM │     │  ~28 GB VRAM  │     │               │
      └───────────────┘     └───────────────┘     └───────────────┘
                                    │
                                    │ el AMD deja de servir chat
                                    ▼
                        ┌──────────────────────────────┐
                        │  inference_relief_daemon.py  │
                        │  (nodo Intel, RTX 3060)      │
                        │  qwen2.5-coder:7b · :11434   │
                        │  102 tok/s · 0.3s en caliente │
                        └──────────────────────────────┘
```

### Piezas

| Archivo | Dónde | Qué hace |
|---------|-------|----------|
| `platform/deploy/amd/gpu_switch.py` | AMD | Plano de control: `status`, `switch <modo>`, `selftest`, `watch`, `pin` |
| `platform/deploy/amd/docker-compose.video.yml` | AMD | ComfyUI sobre ROCm 10.2, puerto 8188 |
| `platform/systemd/inneros-gpu-scheduler.service` | AMD | Aplica el horario cada 120 s |
| `platform/scripts/inference_relief_daemon.py` | Intel | Detecta el modo del AMD y mantiene el 7B listo |
| `platform/scripts/warm_local_models.py` | Intel | Precarga el 7B al arrancar (evita 109 s en frío) |
| `platform/systemd/inneros-inference-relief.service` | Intel | Corre el daemon de relevo |
| `platform/systemd/inneros-warm-models.service` | Intel | Precarga al boot |

### Stack ROCm reconciliado (un solo 10.2 para los dos contenedores)

| Contenedor | Imagen | ROCm | PyTorch |
|------------|--------|------|---------|
| vLLM (chat) | `rocm/vllm:rocm10.1.0_ubuntu24.04_py3.14-pytorch_2.13.0_vllm-0.29.0` (activo) · `rocm/vllm:rocm10.2.0...` (pendiente de prueba) | 10.1 → 10.2 | 2.13 → 2.14 |
| ComfyUI (video) | `rocm/pytorch:rocm10.2.0_ubuntu24.04_py3.12_pytorch_release_2.14.0` | 10.2 | 2.14 |

Antes `docker-compose.video.yml` fijaba `rocm7.2` mientras la doc y vLLM ya
usaban 10.x: dos stacks ROCm distintos sobre la misma R9700 (gfx1201). El
compose de video se actualizó a 10.2; la imagen de vLLM activa sigue en 10.1
hasta validar la 10.2 en un contenedor aparte (ver §9).

## 3. Cómo se usa (tres formas, de menos a más automática)

### a) A mano — un comando

```bash
gpu_switch.py status                    # qué está corriendo
gpu_switch.py switch video --reason "episodio 12"
gpu_switch.py switch chat
gpu_switch.py pin chat --hours 8        # bloquea el automático 8 h
```

### b) Por horario — automático

Ventana por defecto en `/home/rlopez/data/ralfia/gpu-schedule.json`:

```json
{
  "enabled": true,
  "windows": [
    {"mode": "chat",  "start": "07:00", "end": "23:00"},
    {"mode": "video", "start": "23:00", "end": "07:00"}
  ]
}
```

`inneros-gpu-scheduler.service` lee este archivo cada 120 s y cambia el modo
cuando la ventana lo pide. Un `pin` activo gana sobre el horario y expira solo.

### c) Por agente — desde MCP / coordinación

Un agente puede llamar al switcher como cualquier otro comando del nodo.
`switch` devuelve JSON con `ok`, `mode`, `elapsed_s`, `vram_free_gb`.

## 4. Garantías que el switcher hace cumplir

1. **Nunca deja la GPU sin servicio si había uno sano.** Si el modo nuevo no
   levanta dentro de su timeout, detiene el contenedor fallido y vuelve al
   anterior; el resultado se reporta con `recovered` (true/false) y
   `rolled_back_to`. Antes de recuperar el anterior se hace `stop_mode(target)`
   para que no peleen por la misma VRAM.
2. **Verifica la VRAM real antes de arrancar y aborta si no puede.** `docker stop`
   devuelve el control antes de que el driver suelte los buffers. El switcher
   lee `/sys/class/drm/card1/device/mem_info_vram_{total,used}` (sysfs, no
   amd-smi: el host ya no tiene ROCm y el binario solo existe dentro del
   contenedor). Si tras 12 intentos la VRAM sigue ilegible o por debajo del
   umbral, **no arranca a ciegas**: recupera el modo anterior y devuelve
   `error: vram_no_verificada`.
3. **Lock exclusivo de transición.** `_SwitchLock` (`O_CREAT|O_EXCL` con TTL y
   detección de dueño muerto) serializa scheduler, CLI y agentes. Dos switches
   simultáneos no pueden dejar la GPU en un estado que nadie pidió.
4. **Protección de trabajos activos.** Antes de bajar `video` se consulta
   `/queue` de ComfyUI (render en curso) y la VRAM usada. Si hay render, se
   espera a que drene (`INNEROS_GPU_DRAIN_WAIT_S`, default 60 s) o se rechaza
   con `trabajo_video_activo`; `--force` lo permite guardando un checkpoint.
5. **Checkpoints y recuperación.** Los renders interrumpidos se guardan en
   `gpu-interrupted-jobs.json`; al volver a `video` se reenvían a `/prompt`
   (`recover_interrupted_jobs`).
6. **Registra cada cambio.** `gpu_mode_events` en Mongo + historial en
   `/home/rlopez/data/ralfia/gpu-mode.json` con actor, motivo y duración.
7. **`is_healthy("video")` no miente.** Además de `/system_stats` exige
   `/object_info` (nodos ComfyUI cargados) y que los pesos Wan2.1 existan en
   disco. `gpu_switch.py selftest` valida pesos + nodos.

## 5. Por qué el relevo de Intel no es opcional

Cuando el AMD pasa a `video`, el 30B desaparece. Sin relevo, cualquier agente
que pida chat espera en cola hasta que termine el episodio (minutos).

El Intel tiene una RTX 3060 de 12 GB con `qwen2.5-coder:7b` que responde en
**0.3 s** y **~102 tok/s** en caliente. No es el 30B, pero sirve para
clasificación, resumen, extracción y borradores — y sobre todo **responde**.

### Tres defectos que había que arreglar para que funcionara

| Defecto | Efecto | Arreglo |
|---------|--------|---------|
| `ollama.service` estaba `disabled` | Tras cualquier reboot no había modelos | `systemctl enable --now ollama` |
| `capacity_governor` expulsaba todo modelo fuera de `INTEL_BASELINE_MODELS` (`qwen2.5vl:7b`) cada 30 s con `api_keep_alive_0` | El 7B se descargaba 5 s después de cargarse | Añadir el relevo a `INTEL_BASELINE_MODELS` (env `INNEROS_RELIEF_MODEL`) |
| Primera carga en frío: **109 s** (init CUDA + pesos) | La primera petición durante un video parecía un cuelgue | `warm_local_models.py` precarga al boot; `keep_alive=24h` |

## 6. Medido, no estimado (2026-12-15)

| Métrica | Valor |
|---------|-------|
| VRAM libre en `idle` | 34.14 GB (de 34.2) |
| `idle → chat` (arranque vLLM completo) | 389.8 s |
| `chat → idle` (libera VRAM) | ~5 s |
| vLLM 30B en caliente | 53.8 tok/s (1 req) → 133.7 tok/s (8 req) |
| Intel 7B caliente | 0.30–0.41 s · 102 tok/s · 100% GPU |
| Intel 7B primera carga | 109 s (ahora precargado al boot) |
| Disco AMD tras purgar ROCm del host | 234 GB / 53% usado · 213 GB libres |

## 7. Límites honestos

- **El relevo es un 7B.** Para código complejo y razonamiento largo no
  sustituye al 30B. Su trabajo es que no haya silencio, no que sea igual.
- **Hay dos árboles Comfy en AMD (2026-12-28).** El que sirve `:8188` es
  `inneros-comfyui-amd` → `/home/rlopez/apps/ComfyUI` con **Wan 2.2 TI2V 5B**
  (`wan2.2_ti2v_5B_fp16`, `wan2.2_vae`, `umt5_xxl_fp16`) y nodos nativos
  `Wan22*`. El compose `inneros-video-studio` / `var/video_studio` tiene
  **Wan 2.1 1.3B** y **no está corriendo**. `gpu_switch.py` debe parar el
  contenedor vivo, no solo el del compose; si no, `switch chat` deja Comfy
  peleando VRAM con vLLM. Detección: `inneros_core_runtime/amd_gpu_lane_detect.py`.
  Generación E2E Wan 2.2 **no** está certificada (faltan tests de render real).
- **El catálogo Wan2.1** (`wan2.1_t2v_1.3B_fp16`, `umt5_xxl_fp8_e4m3fn_scaled`,
  `wan_2.1_vae`) sigue en `var/video_studio` para el compose de gpu_switch.
- **El horario 07:00–23:00 chat / 23:00–07:00 video es un default.** Si Rafael
  trabaja de noche, `pin chat --hours N` lo respeta.
- **Kubernetes no está involucrado.** No hace falta: el turno es un estado de
  dos contenedores, no un scheduler de clúster. K8s sería peso sin beneficio
  aquí; el switcher hace lo mismo con 200 líneas y se depura leyendo su JSON.

## 9. Prueba funcional de video (pendiente de completar)

El objetivo es una generación real de principio a fin con Intel sirviendo
inferencia (relevo 7B) mientras la R9700 renderiza.

Estado 2026-12-28 (solo lectura, **sin** `switch`): Comfy vivo en
`inneros-comfyui-amd`, HTTP 8188=200, vLLM :8000 abajo, nodos Wan22 presentes,
pesos 2.2 en `/home/rlopez/apps/ComfyUI/models`. Falta un POST `/prompt` E2E
certificado. No usar el compose `inneros-video-studio` en paralelo (:8188).

Pasos (cuando el owner autorice bajar video):
1. `gpu_switch.py switch video` — debe `docker start inneros-comfyui-amd` si
   el contenedor existe; no levantar un segundo Comfy.
2. `gpu_switch.py selftest` — pesos 2.1 **o** 2.2 + nodos `/object_info`.
3. Workflow TI2V 5B a `POST :8188/prompt`; salida en el árbol **vivo**
   (`/home/rlopez/apps/ComfyUI/output/`), no solo `var/video_studio`.
4. Intel: `curl :11434/api/chat` con `qwen2.5-coder:7b` (~0.3 s en caliente).

## 8. Verificación rápida

```bash
# en AMD
python3 gpu_switch.py status
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/v1/models

# en Intel
cat /home/rlopez/data/ralfia/relief-state.json
ollama ps        # debe mostrar qwen2.5-coder:7b 100% GPU

# desde Windows por Tailscale
ssh rlopez@100.72.153.124
ssh rlopez@100.94.99.12
```
