#!/usr/bin/env python3
"""Prueba funcional de punta a punta de video en el nodo AMD (ComfyUI).

Manda un workflow Wan2.1 T2V 1.3B mínimo a `POST :8188/prompt`, espera a que
termine y comprueba que el archivo de video existe y pesa > 0. No sustituye
a una revisión visual: prueba que el pipeline completo (pesos, VAE, text
encoder, sampler, decoder) puede producir un archivo, no solo que el servidor
responde.

Uso:
  python3 video_t2v_smoke.py            # 2s, 480x832, 4 steps (rápido)
  python3 video_t2v_smoke.py --wait 900
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8188"
OUT_DIR = Path("/home/rlopez/inneros/inneros_core/var/video_studio/ComfyUI/output")


def _get(path: str, timeout: float = 10.0):
    with urllib.request.urlopen(f"{BASE}{path}", timeout=timeout) as r:
        return json.loads(r.read().decode())


def _post(path: str, body: dict, timeout: float = 30.0):
    req = urllib.request.Request(
        f"{BASE}{path}", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def build_workflow(prompt: str, *, frames: int = 33, width: int = 480,
                   height: int = 832, steps: int = 4) -> dict:
    """Workflow mínimo Wan2.1 T2V 1.3B en formato API de ComfyUI."""
    return {
        "1": {
            "class_type": "CLIPLoader",
            "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                       "type": "wan"},
        },
        "2": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["1", 0], "text": prompt},
        },
        "3": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["1", 0],
                       "text": "static, blurry, low quality, watermark"},
        },
        "4": {
            "class_type": "UNETLoader",
            "inputs": {"unet_name": "wan2.1_t2v_1.3B_fp16.safetensors",
                       "weight_dtype": "default"},
        },
        "5": {
            "class_type": "ModelSamplingSD3",
            "inputs": {"model": ["4", 0], "shift": 8.0},
        },
        "6": {
            "class_type": "EmptyHunyuanLatentVideo",
            "inputs": {"width": width, "height": height,
                       "length": frames, "batch_size": 1},
        },
        "7": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["5", 0], "positive": ["2", 0], "negative": ["3", 0],
                "latent_image": ["6", 0], "seed": 42, "steps": steps,
                "cfg": 6.0, "sampler_name": "euler", "scheduler": "simple",
                "denoise": 1.0,
            },
        },
        "8": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["7", 0], "vae": ["9", 0]},
        },
        "9": {
            "class_type": "VAELoader",
            "inputs": {"vae_name": "wan_2.1_vae.safetensors"},
        },
        "10": {
            "class_type": "CreateVideo",
            "inputs": {"images": ["8", 0], "fps": 16},
        },
        "11": {
            "class_type": "SaveVideo",
            "inputs": {"video": ["10", 0], "filename_prefix": "inneros_smoke",
                       "format": "mp4", "codec": "h264"},
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", default="a calm lake at sunrise, gentle ripples, cinematic")
    ap.add_argument("--wait", type=int, default=900)
    ap.add_argument("--frames", type=int, default=33)
    args = ap.parse_args()

    info = _get("/object_info")
    missing = [n for n in ("CLIPLoader", "UNETLoader", "KSampler", "VAEDecode", "SaveVideo")
               if n not in info]
    if missing:
        print(json.dumps({"ok": False, "error": "nodos_faltantes", "missing": missing}))
        return 1

    wf = build_workflow(args.prompt, frames=args.frames)
    res = _post("/prompt", {"prompt": wf})
    prompt_id = res.get("prompt_id")
    print(json.dumps({"ok": True, "prompt_id": prompt_id, "queued": True}))
    if not prompt_id:
        return 1

    deadline = time.time() + args.wait
    while time.time() < deadline:
        hist = _get(f"/history/{prompt_id}")
        if prompt_id in hist:
            entry = hist[prompt_id]
            status = (entry.get("status") or {}).get("status_str") or "unknown"
            outputs = entry.get("outputs") or {}
            files = []
            for node in outputs.values():
                for v in (node.get("videos") or []) + (node.get("images") or []):
                    files.append(v.get("filename"))
            on_disk = []
            for f in files:
                if not f:
                    continue
                p = OUT_DIR / f
                if p.is_file() and p.stat().st_size > 0:
                    on_disk.append({"file": str(p), "bytes": p.stat().st_size})
            print(json.dumps({"ok": bool(on_disk) and status == "success",
                              "status": status, "files": on_disk}, indent=2))
            return 0 if on_disk and status == "success" else 1
        time.sleep(5)
    print(json.dumps({"ok": False, "error": "timeout", "prompt_id": prompt_id}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
