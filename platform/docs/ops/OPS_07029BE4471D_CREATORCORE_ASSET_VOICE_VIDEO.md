# OPS ops_07029be4471d — Prueba D real: asset CreatorCore en app + estado voces/video

## Prueba D: OK

- Se renderizó un shot real del storyboard existente `sb_622c67edc8` mediante CreatorCore Local Studio.
- Prompt: “Futuristic tech laboratory with holographic displays and digital interfaces”.
- Modelo: RealVisXL_V5.0_fp16 en ComfyUI Intel RTX3060.
- Resultado: PNG real **665.279 bytes**, 1024×576 nativo, 12.15 s, sampler dpmpp_2m/karras.
- El asset se incorporó en una app HTML de prueba (`creatorcore_asset_app`) y se abrió en Chrome Windows: imagen cargada `naturalWidth=1024`, `naturalHeight=576`, HTTP 200.
- Capturas: `outputs/evidence/p4_creatorcore_realvisxl_devstudio_shot.png` y `p4_asset_used_in_test_app.png`.

## Voces: instaladas y con muestras reales

Motores instalados: Qwen3-TTS (Apache-2.0), Chatterbox multilingüe (MIT), XTTS v2 (CPML no comercial), Kokoro (Apache-2.0) y Piper (MIT). Perfil autorizado `rafael`: 12 muestras, 7 referencias limpias recomendadas. Existen muestras reales generadas para Rafael con Chatterbox, Qwen3-TTS y XTTS en español/inglés. Evidencia: `p4_voice_rafael_chatterbox_es.wav`, `p4_voice_rafael_qwen3tts_es.wav` y `ops_07029be4471d_creatorcore_asset_voice_video_validation.json`.

Clonación solo para voces con consentimiento y perfil autorizado. XTTS CPML tiene restricción no comercial.

## Video: no todo está instalado/listo

- Imagen, diseño, voz y renderer/FFmpeg: disponibles.
- Video completo con movimiento AMD: **pendiente**. ComfyUI AMD no está activo, `/api/motion/capabilities` devuelve conexión rechazada, Wan 2.2 no está instalado y vLLM Qwen3-Coder ocupa la VRAM principal AMD. No se interrumpió ni se cambió la asignación GPU.
- Los perfiles GPU existentes ya contemplan `image_production`, `video_production` y `hybrid_light`, pero no se programaron horarios ni se aplicaron cambios.

Evidencia versionada: `platform/var/evidence/ops_07029be4471d_creatorcore_asset_voice_video_validation.json`.
