# InnerOS Universal Artifact Delivery V1 — P1-A/P1-B

**Fecha:** 2026-12-25  
**Incidencia:** https://github.com/Rafa-Innerchispa/ralphiia-ecosystem-core/issues/9  
**Estado:** P1-A entregado y verificado; P1-B base universal operativa.

## Diagnóstico del incidente

- El MP4 original existe en Intel 1.4:
  `/home/rlopez/data/ralfia/creatorcore_storage/video_jobs/1c0a3cba1876bf62560eb370/clip.mp4`
- Tamaño: **807734 bytes**.
- SHA-256: `10da8b06049af7260620997f35a8c36f115a01b513eed4821039900e3b0bd343`.
- `ffprobe`: H.264, 1280×704, 24 fps, 133 frames, 5.541667 s.
- El host público real de Studio es **`studio-privado.creatorcore.ai`**, no `creatorcore.ai`.
  - Cloudflare Tunnel `opportunityops-cloudflared.service` (`~/.cloudflared/opportunityops.yml`) enruta `studio-privado.creatorcore.ai` y `studio-privado.pcdoctor.ai` a `http://127.0.0.1:8767`.
  - `creatorcore.ai` es la web institucional; por eso las rutas relativas terminaban en 404 HTML.
- `studio-privado.creatorcore.ai` exige sesión privada; las rutas nuevas `/api/v1/artifacts/*` aceptan sesión Studio o un token HMAC firmado, con expiración y alcance.

## Cambios AntiGravity localizados y completados

AntiGravity había creado:
- `platform/inneros_core_runtime/universal_artifacts.py`
- `platform/inneros_core_runtime/capability_gateway_artifacts.py`
- `platform/tests/test_universal_artifact_delivery.py`
- Studio commit `c6dc27e` (`studio/artifact_routes.py`, integración en `server.py`).

Pero el gateway MCP no las registraba (`capability_gateway.py` no llamaba a `register_artifact_capabilities`), `media.get_result.v1` solo buscaba jobs de voz/lipsync y Studio main no tenía `c6dc27e`. Se corrigió:
- Registro de las 10 capacidades `artifacts.*.v1` en `capability_gateway.py`.
- `studio_media_service.get_media_result()` resuelve jobs CreatorCore/Wan mediante `universal_artifacts` y devuelve URLs HTTPS absolutas.
- `studio.job_query.v1` (`kind=creatorcore_video`) enriquece la respuesta con `artifact_id`, URLs absolutas, hash y tamaño.
- SSRF guard en `source_url` (solo HTTPS + resolución DNS global; bloquea loopback/privadas/link-local) y revocación real de shares.
- `c6dc27e` enviado a `main` de `inneros-local-studio`.
- `main` de `innerops-agentic-platform`: `9e4e4db` (y commits previos `4d16f57`, `c409d73` de otros agentes respetados).

### Cross-node AMD (gateway que usa ChatGPT)

`mcp-chatgpt.creatorcore.ai` enruta al perfil `chatgpt_compact` en AMD 1.5 (`:8112`), no al gateway de Intel. Se detectó y corrigió:

- AMD no tenía los blobs ni el registro JSON de Intel; `artifacts.download.v1`/`preview.v1` fallaban con `artifact_file_missing_on_storage`.
- La firma de tokens usaba una clave distinta en AMD (`invalid_signature` en Intel).
- Se añadió replicación automática AMD→Intel de blobs y de documentos de registro/share antes de devolver URLs firmadas.
- `download_artifact_url()` y `preview_artifact_url()` ya no exigen que el blob exista en el nodo del gateway; la existencia se valida en el host de entrega.
- Se configuró `INNEROS_ARTIFACT_SIGNING_SECRET` compartido en Intel Studio/MCP y AMD MCP (valor no versionado) y se reiniciaron ambos gateways/perfiles.
- Verificación AMD real: `media.get_result.v1`, `artifacts.get.v1`, `artifacts.download.v1`, `artifacts.preview.v1` OK; PDF registrado desde AMD (`art_f9634b2a904146f3`) descargó 200 desde Intel; share creado en AMD dio 200 y tras revocarlo dio 403.
- Commits: `2fdcbe1`, `325f964`, `0e59347`.

## Capacidades MCP disponibles

- `artifacts.register.v1`
- `artifacts.get.v1`
- `artifacts.list.v1` (incluye búsqueda por `query`)
- `artifacts.download.v1`
- `artifacts.preview.v1`
- `artifacts.share.v1`
- `artifacts.revoke.v1`
- `artifacts.backup.v1`
- `artifacts.link.v1`
- `artifacts.versions.v1`

Contratos existentes corregidos:
- `media.get_result.v1` ahora devuelve `artifact_id`, `filename`, `mime`, `size_bytes`, `sha256`, `download_url`, `playback_url`, `expires_at`, `authentication_required`.
- `studio.job_query.v1` devuelve URLs absolutas para jobs CreatorCore terminados.

## Entrega del MP4 original (P1-A)

- `artifact_id`: `art_9c30e10c6b314dc8`
- `job_id`: `1c0a3cba1876bf62560eb370`
- Nombre: `InnerSpark_IS01_prueba_heroica_chispa_1c0a3c.mp4`
- Share temporal: `shr_2cd6a291e67642` (7 días, descarga y preview habilitados; enlace firmado no se guarda como referencia permanente).
- Verificación externa con `httpx` desde Intel contra Cloudflare:
  - share/preview: HTTP 200, `video/mp4`, 807734 bytes, SHA exacto.
  - download: HTTP 200, `attachment; filename="InnerSpark_IS01_prueba_heroica_chispa_1c0a3c.mp4"`, 807734 bytes, SHA exacto.
  - Range `bytes=0-2047`: HTTP 206, `Content-Range: bytes 0-2047/807734`.
- Evidencia local: `outputs/evidence/is01_delivery_link_verify.json` (sin imprimir tokens en documentación).

## PDF de prueba (P1-B)

- `artifact_id`: `art_851db13eb2a44356`
- `P1A_SMOKE_DOC.pdf`, 51 bytes, `application/pdf`, SHA-256 `eadef7418e14af08d4dab416d408d94121199f49e60eed1caa7a6bec3b16ebe0`.
- Registrado por `artifacts.register.v1` (base64), descarga externa 200, preview inline 200, dedupe/versiones disponibles.
- Share antes de revocar: 200; después de `artifacts.revoke.v1`: 403.
- Respaldado en Google Drive: `Ralphi-IA-Gdrive:InnerChispa/InnerOS/Artifacts/tests/2026/v1/art_851db13eb2a44356_P1A_SMOKE_DOC.pdf`.
- Página Notion: `441cb2de-eb0f-81fe-9bfe-cb13b9b6ada1` (doc_id `ART-P1A-PDF-001`), vinculada por `artifacts.link.v1`.

## Google Drive y Notion

- Drive (rclone `Ralphi-IA-Gdrive`) verificado y respaldo del video:
  `Ralphi-IA-Gdrive:InnerChispa/InnerSpark/IS01/video/2026/v1/art_9c30e10c6b314dc8_InnerSpark_IS01_prueba_heroica_chispa_1c0a3c.mp4` (807734 bytes).
- Notion: página del índice IS01 `441cb2de-eb0f-8175-aa00-ebfc43e5a7ae` (doc_id `ART-IS01-001`) con `artifact://art_9c30e10c6b314dc8` como referencia permanente; enlace firmado temporal no es la referencia permanente.
- El almacenamiento local sigue siendo la fuente operativa si Drive/Notion fallan; `backup_artifact` devuelve error controlado si rclone falla.

## Seguridad verificada

- Sin token: 401.
- Token manipulado: 401.
- Path traversal: 404.
- Share revocado: 403 (tanto `/share/{id}` como intento directo con token de share).
- SSRF (`https://127.0.0.1/...`): bloqueado con `source_url_private_or_reserved_address_blocked`.
- Solo se aceptan raíces internas allowlisted; no se expone `storage_location` en respuestas.
- `FileResponse` entrega `Content-Disposition`, `Content-Length`, `Accept-Ranges` y `Range`.
- Auditoría de accesos en `/home/rlopez/data/ralfia/inneros_artifacts/artifact_access.jsonl`.

## Pruebas ejecutadas

- `pytest platform/tests/test_universal_artifact_delivery.py platform/tests/test_capability_gateway_studio_creatorcore.py -q`: **13 passed**.
- Prueba MCP real: `capability_search("artifacts")`, `capability_describe`, `capability_invoke` para `artifacts.get.v1`, `artifacts.download.v1`, `media.get_result.v1`, `studio.job_query.v1`.
- Prueba HTTP externa real del MP4 y PDF; Share/Revoke; SSRF; path traversal.
- Nota: `test_capability_gateway_media.py` conserva un fallo previo de límite de búsqueda (`voice` devuelve 10 resultados por defecto y no incluye todas las capacidades); no fue introducido por este cambio y se documenta como pendiente separado.

## Rollback

- Plataforma: revertir `9e4e4db` y `4d16f57` en `Rafa-Innerchispa/innerops-agentic-platform`, sincronizar `inneros-platform-fleet-sync.service` y reiniciar `ralfia-mcp.service` + perfiles.
- Studio: revertir `c6dc27e` en `Rafa-Innerchispa/inneros-local-studio` y reiniciar `inneros-local-studio.service`.
- El registro de artefactos y shares está en JSON/Mongo (`/home/rlopez/data/ralfia/inneros_artifacts/` + `pcdoctor_swarm.inneros_artifacts`); no borrar blobs al revertir código.
- No se regeneró el video ni se modificó el proyecto IS01.

## QA independiente (ChatGPT) — DNS, PDF multipágina, Drive, Notion, expiración

- **DNS público:** `studio-privado.creatorcore.ai` resuelve A `172.67.212.1` y `104.21.53.103` en 1.1.1.1, 8.8.8.8, 9.9.9.9, Google DoH, Intel y Windows. TTL ~276 s. Cloudflare delante.
- **Reverse proxy:** `opportunityops-cloudflared.service` con `~/.cloudflared/opportunityops.yml` enruta `studio-privado.creatorcore.ai` → `http://127.0.0.1:8767` (Studio Intel). `studio-privado.pcdoctor.ai` resuelve pero devuelve challenge Cloudflare 403 para curl; el host canónico es `studio-privado.creatorcore.ai`.
- **Conectividad externa real:** desde Windows, vía Cloudflare (`172.67.212.1`): descarga HTTP 200, `video/mp4`, 807734 bytes, SHA exacto; Range `bytes=0-1023` → HTTP 206. `curl` de Intel y Windows resuelven y conectan; `studio-privado.creatorcore.ai/health` responde 401 privado (esperado sin sesión).
- **Fallo de ChatGPT curl error 6:** el DNS público es correcto; el entorno de ejecución de ChatGPT no resuelve el hostname, coherente con una restricción de DNS/egress del sandbox de ChatGPT, no con un fallo del dominio ni del túnel. **Tailscale no es necesario para el navegador externo autorizado**; ChatGPT no entra en la tailnet. El MCP de ChatGPT sí llegó al gateway y ejecutó las pruebas; para descargar bytes desde el sandbox de ChatGPT habría que habilitar egress/DNS en ese entorno, pero la entrega al usuario es por navegador.
- **PDF real multipágina:** `P1A_MULTIPAGE_TEST.pdf` (reportlab, 3 páginas, 2826 bytes, SHA-256 `cd35df66bd968fdbdafd3888c2191b8c178188742a06008e3c071d769f08995a`, artifact `art_53a3a081962444a6`): descarga 200, preview inline 200, 3 páginas verificadas.
- **Recuperación desde Google Drive:** video restaurado desde Drive a `/tmp` con SHA exacto (`10da8b...`); PDF multipágina y PDF corto restaurados con SHA exacto (`cd35df...`, `eadef7...`).
- **Notion:** página IS01 (`441cb2de-eb0f-8175-aa00-ebfc43e5a7ae`) y página PDF (`441cb2de-eb0f-81fe-9bfe-cb13b9b6ada1`) consultadas por API: HTTP 200, bloques con `artifact://`, SHA y ruta Drive.
- **Expiración real:** share `shr_1bc78fe697c744` con TTL 60 s: 200 antes de expirar; tras 66 s → HTTP 401 `share_expired`.
- **Revocación:** share `shr_69cf3b45b1d649`/`shr_de4532746c6044` desde AMD: 200 antes de revocar; tras `artifacts.revoke.v1` → HTTP 403 `share_revoked`.
- **Enlace vigente:** share `shr_cf9d15230c804d`, expira `2027-01-01T22:22:11+00:00`, verificado desde Windows con 200/206.
- **Redundancia:** almacenamiento local Intel + copia Google Drive + índice Notion + Mongo/JSON registry; los servicios se reiniciaron varias veces y los artefactos siguieron recuperables.

## Pendientes explícitos

- Prueba en vivo desde la sesión externa de ChatGPT (el gateway MCP ya está actualizado y probado internamente).
- YouTube: no existe aún conector de subida autorizado; `google_services_oauth.py` solo tiene scope `youtube.readonly`. No se publicó nada.
- Resiliencia formal con Drive/Notion caídos y reinicio controlado de nodos (se verificó el camino de error controlado y la fuente local).
- Completar producción IS01 de 5–6 minutos; este incidente solo recuperó el clip existente sin regenerarlo.
