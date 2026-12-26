# CreatorCore Production Director V1

**Fecha:** 2026-12-26  
**Proyecto de aceptación:** InnerSpark IS01 `doc_316e314652`  
**Estado:** `studio.production.v1` desplegado; demo de 25 s completado y en `private_review`; continuación full implementada con el mismo `production_id`.

## Capacidad MCP

`studio.production.v1` acciones: `create`, `validate`, `start`, `status`, `pause`, `resume`, `retry`, `cancel`, `review`, `export`, `continue_full`, `list`.

- Servicio durable: `inneros-production-director.service` en Intel 1.4.
- Estado SQLite: `/home/rlopez/data/ralfia/creatorcore_storage/productions/productions.sqlite3`.
- Etapas: `VALIDATING → PLANNING → NARRATION → VISUALS → ASSEMBLY → QUALITY_CHECK → EXPORT → PRIVATE_REVIEW`.
- Reutiliza Studio APIs existentes: narración Kokoro, Wan on-demand, edición FFmpeg, Universal Artifact Delivery y GPU lease router.
- No publica automáticamente; los artefactos quedan en revisión privada.

## Demo 25 s — `prod_781288468d6d`

- Proyecto: `doc_316e314652` (V2 preservado; proyecto anterior `doc_67cb3ea10c` intacto).
- Preflight: Studio, video_ai, narración, edición, GPU y assets reutilizables OK.
- Narración Kokoro `kokoro:em_alex`, velocidad 1.05, 428 caracteres capítulo 1; job `f3561510f36685aabc7ddc40`.
- Visuales: reutilización del clip Wan existente `art_9c30e10c6b314dc8` (`job:1c0a3cba1876bf62560eb370`) y clips InnerSpark existentes; no se regeneró el video.
- Montaje FFmpeg: job `b56b6ac269389d83195bf967`, 5 clips con crossfade, narración, música `ambient_pad`, subtítulos ASS y logo.
- QA: **OK**; H.264/AAC, 1280×704, 24 fps, **25.917 s**, **9625081 bytes**, SHA-256 `977bf56a07f5a7324cffad4c40ddb1880291b92d74bf14163935e075cedebe9e`.
- Estado final: **`private_review`**, progress 100, error null.
- Enlace firmado temporal de reproducción/descarga disponible vía `artifacts.get.v1` / share `shr_9b057871dafc4e` (expira 2027-01-02T00:46:24+00:00); no es referencia permanente.
- Verificación externa Windows: descarga HTTP 200 `video/mp4` 9625081 bytes SHA exacto; Range `bytes=0-1023` → HTTP 206.
- Evidencia: `outputs/evidence/prod_is01_demo_final.json`.

## Artefactos exportados

| Artefacto | artifact_id |
|---|---|
| MP4 | `art_bf2470161e834ec3` |
| WAV maestro | `art_a9687e18266b4999` |
| SRT | `art_b1500e24ac1a4b18` |
| Manifiesto | `art_cbe837bf95464027` |
| Informe QA | `art_5bbe2a27b0ab4404` |
| Guion | `art_5bd3f2c6cd8f4708` |
| Storyboard | `art_e69f2dd6b4ed43ec` |
| Hoja de contacto | `art_326557a007c14453` |
| Paquete fuente ZIP | `art_6880fda70d8c45da` |

- Google Drive: `Ralphi-IA-Gdrive:InnerChispa/InnerSpark/IS01/production/prod_781288468d6d/v1/` (MP4, WAV, ZIP verificados).
- Notion: página `442cb2de-eb0f-8112-8cb5-ef5b6e0c866c`, `production://prod_781288468d6d`, vinculada al MP4.

## Corrección de duración

- `documentary_engine.py` y `server.py`: `target_seconds` canónico; migración SQLite; `target_minutes` conservado como legado; PATCH acepta `target_seconds`.
- Proyecto `doc_316e314652` actualizado a 10 capítulos con duraciones 25, 40, 40, 40, 40, 40, 40, 45, 40, 10 = **360 s**.
- Studio commit `6d17c62`.

## Continuar documental completo

`studio.production.v1 action=continue_full` con `owner_approved=true` promueve el mismo `production_id` de demo a `scope=full`, conserva snapshot de artefactos demo, resetea etapas y planifica 70+ shots Wan on-demand con checkpoints por clip. No se ejecutó la generación completa en esta corrida porque implica horas de GPU; queda lista para continuar con el mismo `production_id` sin nueva orden manual por clip.

## Commits / rollback

- `innerops-agentic-platform` main: `b3feeb9900dcb80ca465290226a0f0db7f3d2e0a` (código base `b4e2f9d`, export `3e552b9`, `continue_full` `b3feeb9`).
- `inneros-local-studio` main: `6d17c62`.
- Rollback: revertir commits de production director en platform, sincronizar flota, detener/deshabilitar `inneros-production-director.service`, reiniciar `ralfia-mcp.service` y perfiles; revertir `6d17c62` en Studio y reiniciar `inneros-local-studio.service`. No borrar artefactos/DB de producciones.
