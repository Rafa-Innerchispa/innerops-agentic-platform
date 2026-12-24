#!/usr/bin/env python3
"""Run one CreatorCore LTX video job under the exclusive GPU lease router."""
from __future__ import annotations
import argparse, json, os, sys
from pathlib import Path
import httpx

STUDIO_ROOT = Path(os.getenv("INNEROS_CREATORCORE_STUDIO_ROOT", "/home/rlopez/inneros/inneros_core/var/local_execution/worktrees/Rafa-Innerchispa__inneros-local-studio/antigravity__studio-consolidated-20261208/studio"))
if str(STUDIO_ROOT) not in sys.path: sys.path.insert(0, str(STUDIO_ROOT))
import motion_engine  # noqa: E402

ROUTER = os.getenv("INNEROS_GPU_ROUTER_URL", "http://127.0.0.1:8799").rstrip("/")

def run_job(*, prompt: str, output_mp4: Path, job_id: str = "", ttl_sec: int = 900, ref_image: Path | None = None, width: int = 512, height: int = 320, frames: int = 49, fps: float = 24.0, steps: int = 12, seed: int = 101, allow_dry_run: bool = False) -> dict:
    with httpx.Client(timeout=30) as c:
        st = c.get(ROUTER + "/status").json()
        if st.get("dry_run") and not allow_dry_run:
            return {"ok": False, "error": "router_in_dry_run", "hint": "Activa INNEROS_GPU_ROUTER_DRY_RUN=0 en drop-in cuando el stack esté listo"}
        acq = c.post(ROUTER + "/lease/acquire", json={"job_id": job_id or output_mp4.stem, "ttl_sec": ttl_sec})
        if acq.status_code != 200:
            return {"ok": False, "error": "lease_acquire_failed", "status": acq.status_code, "detail": acq.json() if acq.headers.get("content-type", "").startswith("application/json") else acq.text[:300]}
        token = acq.json()["lease_token"]; job = acq.json()["job_id"]
    try:
        res = motion_engine.generate_ltx_clip(prompt, output_mp4, ref_image=ref_image, width=width, height=height, frames=frames, fps=fps, steps=steps, seed=seed)
        res["lease_job_id"] = job; return res
    finally:
        with httpx.Client(timeout=60) as c:
            try: c.post(ROUTER + "/lease/release", json={"lease_token": token, "reason": "video_job_finished"})
            except Exception as exc: print(json.dumps({"warning": "lease_release_failed", "error": type(exc).__name__}), file=sys.stderr)

def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--prompt", required=True); ap.add_argument("--output", required=True, type=Path); ap.add_argument("--job-id", default=""); ap.add_argument("--ttl-sec", type=int, default=900); ap.add_argument("--ref-image", type=Path); ap.add_argument("--width", type=int, default=512); ap.add_argument("--height", type=int, default=320); ap.add_argument("--frames", type=int, default=49); ap.add_argument("--fps", type=float, default=24.0); ap.add_argument("--steps", type=int, default=12); ap.add_argument("--seed", type=int, default=101); ap.add_argument("--allow-dry-run", action="store_true")
    a = ap.parse_args(); res = run_job(prompt=a.prompt, output_mp4=a.output, job_id=a.job_id, ttl_sec=a.ttl_sec, ref_image=a.ref_image, width=a.width, height=a.height, frames=a.frames, fps=a.fps, steps=a.steps, seed=a.seed, allow_dry_run=a.allow_dry_run)
    print(json.dumps(res, ensure_ascii=False, indent=2)); return 0 if res.get("ok") else 1
if __name__ == "__main__": raise SystemExit(main())
