# Local Design Studio — editorial pack V5 (2026-12-21)

**Correlación ChatGPT:** `CREATORCORE-RECOVERY-20261221`  
**Capability MCP:** `studio.design_pack.v1`  
**Backend:** `inneros-local-studio` en `http://127.0.0.1:8767` (Intel)

## Acciones

| `action` | Uso | Owner approval |
|----------|-----|----------------|
| `get_pack` | Leer presets (checkpoint RealVisXL V5, formatos, art styles) | No |
| `propose_storyboard` | `POST /api/storyboards/propose` con defaults V5 | No |
| `queue_hero_image` | Cola ComfyUI vía `studio.media_generate` image | **Sí** (`owner_approved`) |

## Flujo sugerido para diseño en ChatGPT

1. `capability_invoke("studio.design_pack.v1", {"action": "get_pack"})`
2. `studio.assets.v1` — marcas disponibles
3. `propose_storyboard` con `title` + `brief`; editar shots con `studio.storyboard.v1` → `update_shot`
4. Tras OK humano: `studio.gpu_profile.v1` → `image_production`, luego `queue_hero_image` con `owner_approved: true`
5. Render final: `studio.storyboard.v1` → `render` con `owner_approved: true`

## Tests

```bash
cd platform && PYTHONPATH=. python -m pytest tests/test_studio_design_pack.py \
  tests/test_capability_gateway_studio_creatorcore.py -q
```

## Smoke en Intel

```bash
cd ~/inneros/inneros_core/platform
PYTHONPATH=. venv/bin/python3 scripts/studio_live_smoke.py
# Con propuesta real (requiere Studio + modelo Qwen):
PYTHONPATH=. venv/bin/python3 scripts/studio_live_smoke.py "Brief de diseño para documental InnerOS"
```

Notion doc_id: **`inneros_local_design_studio_v5_20261221`** · https://app.notion.com/p/Local-Design-Studio-V5-studio-design_pack-v1-43ecb2deeb0f81d99b54c68bc0993441 (sync: `scripts/push_studio_v5_notion.py`).