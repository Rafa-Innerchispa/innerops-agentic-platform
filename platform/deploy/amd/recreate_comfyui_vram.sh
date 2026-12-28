#!/bin/bash
# InnerOS — recreate AMD ComfyUI container with VRAM tuning.
# Usage (on AMD 1.5, only when NO video job/lease is active):
#   INNEROS_COMFY_EXTRA_ARGS="--vram-headroom 4" bash recreate_comfyui_vram.sh
# Default tries --vram-headroom 4 (keeps ~4 GB extra free so full-frame Wan VAE
# decode can fit instead of falling back to slow tiled decode).
# Rollback is automatic if ComfyUI does not answer /system_stats within 90 s.
set -euo pipefail
IMAGE="rocm/pytorch:rocm10.2.0_ubuntu24.04_py3.12_pytorch_release_2.14.0"
NAME="inneros-comfyui-amd"
BACKUP="${NAME}-vram-backup"
EXTRA="${INNEROS_COMFY_EXTRA_ARGS:---vram-headroom 4}"
if docker ps --format '{{.Names}}' | grep -qx "$NAME"; then
  echo "ERROR: $NAME is running. Stop video production / wait for release first." >&2
  exit 2
fi
docker rm -f "$BACKUP" >/dev/null 2>&1 || true
if docker inspect "$NAME" >/dev/null 2>&1; then
  docker rename "$NAME" "$BACKUP"
fi
docker run -d --name "$NAME" --network bridge -p 8188:8188 \
  -v /home/rlopez/apps/ComfyUI:/workspace -w /workspace \
  --device /dev/kfd --device /dev/dri \
  -e HIP_VISIBLE_DEVICES=0 -e PYTHONPATH=/workspace/rocm_deps:/workspace \
  -e PYTORCH_ROCM_ARCH=gfx1201 -e PYTHONUNBUFFERED=1 \
  --shm-size 64m "$IMAGE" \
  python3 main.py --listen 0.0.0.0 --port 8188 --disable-auto-launch $EXTRA >/dev/null
echo "Started $NAME with extra args: $EXTRA"
ok=0
for i in $(seq 1 45); do
  sleep 2
  if curl -fsS --max-time 3 http://127.0.0.1:8188/system_stats >/dev/null 2>&1; then ok=1; break; fi
done
if [ "$ok" != "1" ]; then
  echo "ERROR: new ComfyUI did not become ready; rolling back." >&2
  docker logs --tail 30 "$NAME" >&2 || true
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  if docker inspect "$BACKUP" >/dev/null 2>&1; then docker rename "$BACKUP" "$NAME"; fi
  exit 1
fi
echo "OK: ComfyUI ready with $EXTRA. Old container kept as $BACKUP for rollback."
