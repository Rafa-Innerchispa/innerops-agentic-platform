# InnerOS Dev Agent Runtime V1

**Fecha:** 2026-12-25  
**Objetivo:** que Qwen local deje de ser solo un chat y trabaje como un agente de desarrollo persistente al estilo Codex, reutilizando OpenCode, Qwen3-Coder en AMD 1.5 y el `local_execution_plane` existente.

## Qué se añadió

- `platform/scripts/inneros_dev_agent_runtime.py`: runtime durable de tareas.
- `platform/scripts/inneros_opencode_owner_proxy.py`: endpoints autenticados `/panel/api/tasks*` y arranque/parada del runtime.
- `platform/scripts/inneros_devstudio_home.py`: botón **Tarea de agente**, selector de repositorio, panel de estado, evidencias y acciones Aprobar / Rechazar / Reintentar / Cancelar.

No se creó una plataforma nueva: el bucle de herramientas sigue siendo OpenCode; el runtime añade lo que faltaba (cola persistente, worktree aislado, checkpoints, estados reales, revisión y evidencia).

## Flujo de una tarea

1. El owner escribe un objetivo en `/panel` y pulsa **Tarea de agente**.
2. `POST /panel/api/tasks` crea una fila SQLite y un worktree Git aislado mediante `local_execution_plane.create_worktree`.
3. Rama de trabajo: `local-agent/devstudio-dev_<id>`. Nunca se escribe `main` ni se hace push automático.
4. El worker crea una sesión OpenCode en el directorio del worktree y envía un contrato de agente:
   - explorar → planificar → editar → probar → corregir → resumir con evidencia;
   - trabajar solo dentro del worktree;
   - no leer secretos, no cambiar de rama, no hacer push.
5. El runtime consulta `/api/session/{sid}/message`, extrae texto, herramientas y evidencia de pruebas, y guarda checkpoint, diff y archivos modificados.
6. Al terminar, la tarea queda en `review`; el owner decide **Aprobar** (`finished`) o **Rechazar** (`rejected`).

## Estados

`queued → planning → editing → testing → fixing → review → finished`

Estados alternativos: `paused_waiting_gpu` (Qwen no disponible; reintento con backoff), `failed`, `rejected`, `cancelled`.

Reglas duras:

- `cancel` es una compuerta dura: un worker en vuelo no puede resucitar una tarea cancelada.
- Solo `approve` desde `review` pasa a `finished`.
- `retry` crea una sesión nueva en el mismo worktree (los cambios previos siguen visibles).
- No hay auto-push ni auto-publicación.

## Persistencia y evidencia

- SQLite: `/home/rlopez/inneros/inneros_core/var/devstudio_agent_runtime/tasks.sqlite3`
- Tablas: `tasks`, `task_events`.
- Campos de evidencia: `diff_stat`, `diff_check`, `changed_files`, `test_evidence`, `tools`, `last_text`, `checkpoint`.
- Los diffs ignoran ruido de CRLF (`--ignore-cr-at-eol`) para no reportar cambios falsos en repos legados.
- El runtime adopta una sesión OpenCode existente si una respuesta HTTP se pierde después de aceptar el prompt (sin duplicar la petición).

## API (bajo SSO InnerOS y roles admin/tech)

| Método | Ruta | Uso |
|---|---|---|
| POST | `/panel/api/tasks` | Crear tarea `{prompt, repo?}` |
| GET | `/panel/api/tasks?limit=30` | Listar tareas recientes |
| GET | `/panel/api/tasks/{id}` | Detalle, eventos, evidencias |
| POST | `/panel/api/tasks/{id}/approve` | Aprobar revisión |
| POST | `/panel/api/tasks/{id}/reject` | Rechazar revisión |
| POST | `/panel/api/tasks/{id}/retry` | Nuevo intento en el mismo worktree |
| POST | `/panel/api/tasks/{id}/cancel` | Cancelación dura |

Repositorios permitidos inicialmente:

- `Rafa-Innerchispa/inneros-local-studio` → CreatorCore Studio
- `Rafa-Innerchispa/innerops-agentic-platform` → InnerOS Platform

## Capacidad MCP: `studio.dev_agent.v1`

El runtime también está expuesto en el gateway de capacidades MCP:

- `action=list`: lista tareas recientes (`limit`, `status`).
- `action=get`: detalle con estado, herramientas, diff, archivos y evidencia de pruebas.
- `action=create`: crea una tarea persistente en un worktree aislado (`prompt`, `repo`, `title`).
- `action=approve|reject|retry|cancel`: gobierno de la tarea; exige `owner_approved=true`.
- No se abre un segundo worker: el proxy DevStudio sigue siendo el único ejecutor de OpenCode/Qwen; MCP enqueue/lee/gobierna la misma base SQLite (WAL + `busy_timeout`).
- El gateway `ralfia-mcp.service` y los perfiles `chatgpt_compact` / `ide_ops` se reiniciaron para cargar la capacidad.

## Endurecimiento del arranque de Qwen (vLLM)

- `studio/gpu_manager.py`: `ensure_vllm_healthy()` y `_amd_vllm_control("start")` detectan contenedor ausente, lo recrean desde el compose versionado con la imagen ROCm/vLLM validada y esperan `/v1/models` real (hasta 480 s configurables).
- Si el contenedor existe pero murió, se reintenta `docker start` y luego recreación desde compose.
- `platform/scripts/inneros_gpu_lease_router.py`: watchdog cada 5 s; si no hay lease de video activo y Qwen no está sano, llama a `ensure_vllm_healthy()` y repara el túnel Intel si hace falta. Historial de eventos en `gpu_lease_state.json` (`vllm_selfheal`).
- `inneros-opencode-owner-proxy.service` quedó **enabled**; proxy y router usan drop-ins systemd apuntando al runtime canónico sincronizado desde `main`.

## Validación real (25 dic 2026)

1. **Recuperación de contenedor ausente:** se eliminó `inneros-vllm-qwen3-coder-30b-awq`; el controlador lo recreó desde `platform/deploy/amd/docker-compose.vllm.yml` con imagen `rocm/vllm:rocm10.2.0_ubuntu24.04_py3.14-pytorch_2.14.0_vllm-0.32.0`; salud OK en 259,84 s.
2. **Auto-heal del router:** se eliminó de nuevo el contenedor sin llamada manual; el watchdog registró `vllm_selfheal ok=true`, `recovered_by_compose=true`, 255,77 s; túnel `127.0.0.1:18000` respondió 200.
3. **Tarea de documentación (Studio):** `dev_7427c2292f9c`, rama `local-agent/devstudio-dev_7427c2292f9c`, worktree aislado; creó `docs/DEV_AGENT_SMOKE.md`; `diff_check=ok`; aprobada → `finished`.
4. **Tarea de código + pytest (Studio):** `dev_ee78fd5f7e99`, rama `local-agent/devstudio-dev_ee78fd5f7e99`; creó `studio/dev_agent_probe.py` y `studio/tests/test_dev_agent_probe.py`; evidencia pytest `2 passed in 0.02s`; aprobada → `finished`.
5. **Tarea en Platform:** `dev_c34efb93f2c2`, rama `local-agent/devstudio-dev_c34efb93f2c2`; creó `docs/DEV_AGENT_PLATFORM_SMOKE.md`; `diff_check=ok`; quedó en `review` para revisión humana.
6. **Cancelación dura:** `dev_4c0475d108c8` creada y cancelada de inmediato; tras esperar al worker siguió `cancelled` (sin resurrección).
7. **UI pública:** `https://devstudio.pcdoctor.ai/panel` respondió 200 con SSO; sin errores de consola; panel de tarea, rama, worktree, diff y evidencia visibles. Captura: `outputs/evidence/devstudio_agent_runtime_ui.png`.
8. **Ciclo MCP completo:** `capability_search("dev_agent")` encontró `studio.dev_agent.v1`; `capability_invoke` creó la tarea `dev_12de13ec6abe`, el worker la llevó por `planning → editing → review`, produjo `docs/MCP_DEV_AGENT_SMOKE.md` con `diff_check=ok`, y `approve` con `owner_approved=true` la dejó `finished`.
9. **Tests:** `platform/tests/test_capability_gateway_studio_creatorcore.py`: `7 passed in 1.22s`.
10. **Rechazo real desde la UI pública:** tarea `dev_79d4a4994ef1` (Qwen local, sin créditos externos); el worker respondió `RECHAZO_OK` y quedó `review`; se pulsó **Rechazar** en `https://devstudio.pcdoctor.ai/panel` y la tarea quedó `rejected` con evento `rejected` y `rejected_at=2026-12-25T20:25:08.465445+00:00`. Sin errores de consola. Captura: `outputs/evidence/devstudio_reject_ui.png`.
11. **Aprobación con commit local:** `approve` ahora crea un commit únicamente en la rama/worktree aislado (`local-agent/devstudio-dev_<id>`), sin push ni cambios en `main`. Tarea `dev_6cda0f481602`: Qwen creó `studio/dev_agent_commit_probe.py` y `studio/tests/test_dev_agent_commit_probe.py`; pytest `2 passed in 0.02s`; la aprobación produjo commit `8c167e73ab732babb4c7993d8721a85d3b62ace5` y worktree limpio; `main` permaneció en `c6dc27e`.
12. **MCP dentro del bucle del agente:** OpenCode conecta el servidor `inneros_mcp_router` con **25 herramientas** (`~/.local/share/opencode/log/opencode.log`: `mcp connected ... tools=25`). El agente de código puede usar las capacidades InnerOS además de read/write/shell; el runtime conserva el aislamiento por worktree y el contrato de no push.
13. **Publicación explícita de rama:** `studio.dev_agent.v1` añade `action=publish` con `owner_approved=true`; la UI muestra **Publicar rama** solo tras aprobación. Hace `git push -u origin local-agent/devstudio-dev_<id>` y opcionalmente `gh pr create --draft`; nunca fusiona ni escribe `main`. Probado con `dev_6cda0f481602`: rama remota `local-agent/devstudio-dev_6cda0f481602` publicada en `8c167e7`; `main` de Studio permaneció en `c6dc27e`.
14. **Herramienta MCP usada por Qwen dentro del bucle:** tarea `dev_54afb7729ade`; Qwen llamó `await tools["inneros_mcp_router"]["capability_search"]("artifacts")` mediante la herramienta `execute` y devolvió los 10 `artifacts.*.v1` (register/get/list/download/preview/share/backup/link/versions/revoke). Sin modificar archivos; aprobada → `finished`.
15. **Memoria de proyecto entre tareas:** tabla SQLite `project_memory` por repo; al completar una tarea se guardan las últimas 8 entradas (título, estado, diff, pruebas, resumen). `studio.dev_agent.v1` añade `action=memory`. El prompt incluye `CONTEXTO OBLIGATORIO — MEMORIA RECIENTE DEL PROYECTO`. Prueba: tarea `dev_257b1fe1a62b` recordó `task_id anterior: dev_5d19cfc9bd82` y su texto sin usar herramientas ni leer archivos.
16. **Diff completo y log de herramientas en UI:** tarea `dev_fc2fa0103806` creó `docs/DEV_AGENT_DIFF_PROBE.md`; `diff_patch` guardó el diff completo (242 chars, incluye archivo nuevo) y la UI desplegó `write · completed` y el parche. Captura: `outputs/evidence/devstudio_diff_tools_ui.png`; sin errores de consola. Aprobada con commit `38daf7a5bf632426d9c5d0799555fb5ea904bdb4`.
17. **Mapa de repositorio persistente:** tabla `repo_maps`; `studio.dev_agent.v1` añade `action=repo_map` (con `refresh`). Genera y cachea por 1 h: ref/main SHA, tracked files, directorios top-level, root/key files y últimos 6 commits; se inyecta en el prompt. Prueba Studio: `main_sha=c6dc27e`, 23 tracked files; tarea `dev_410e60f37c04` respondió usando el mapa.

## Pendientes explícitos

- Completar la producción IS01 de 5–6 minutos (9 clips restantes + guion aprobado + narración completa + export final); no se declara terminada.
- Validar en vivo el flujo de ChatGPT sobre video y registrar mejoras concretas.
- PR draft opcional (`create_pr=true`) implementado pero no ejecutado aún en un PR real; el push de rama sí está verificado. No existe auto-merge ni push a `main`.
- Limpieza/retención de worktrees antiguos; la memoria, el mapa de repo y la UI de diff/log ya están operativos.
