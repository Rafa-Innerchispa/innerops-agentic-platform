#!/usr/bin/env python3
"""InnerOS GPU Lease Router — exclusive AMD video lease over CreatorCore gpu_manager.

Reuses existing studio/gpu_manager.py (docker stop/start vLLM, locks, telemetry).
Adds exclusive job lease, TTL, renew, watchdog auto-restore and audit state.
Default DRY_RUN=1 is safe for testing; set INNEROS_GPU_ROUTER_DRY_RUN=0 to control GPU.
"""
from __future__ import annotations
import asyncio, json, os, secrets, sys, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from aiohttp import web

STUDIO_ROOT = Path(os.getenv("INNEROS_CREATORCORE_STUDIO_ROOT", "/home/rlopez/inneros/inneros_core/var/local_execution/worktrees/Rafa-Innerchispa__inneros-local-studio/antigravity__studio-consolidated-20261208/studio"))
if str(STUDIO_ROOT) not in sys.path: sys.path.insert(0, str(STUDIO_ROOT))
import gpu_manager  # noqa: E402

HOST = os.getenv("INNEROS_GPU_ROUTER_HOST", "127.0.0.1")
PORT = int(os.getenv("INNEROS_GPU_ROUTER_PORT", "8799"))
DRY_RUN = os.getenv("INNEROS_GPU_ROUTER_DRY_RUN", "1").strip().lower() not in {"0", "false", "no", "off"}
STATE_FILE = Path(os.getenv("INNEROS_GPU_ROUTER_STATE", "/home/rlopez/data/ralfia/creatorcore_storage/manifests/gpu_lease_state.json"))
DEFAULT_TTL = int(os.getenv("INNEROS_GPU_ROUTER_TTL_SEC", "600"))
# Wan 2.2 clips at 1280x704 can take >30 min on the R9700.  Studio renews
# the lease every 25 s; the previous 1800 s hard ceiling expired mid-render
# and made the router restore vLLM over a live ComfyUI job.
# Hard ceiling for renewals from acquired_at.  Warm production batches keep
# renewing every 25 s while clips render; a single 1280x704 clip can already
# take close to two hours on a busy R9700, so 7200 s was too tight and the
# watchdog restored vLLM over a live render at the worst moment.
MAX_TTL = int(os.getenv("INNEROS_GPU_ROUTER_MAX_TTL_SEC", "14400"))
SELFHEAL_SEC = int(os.getenv("INNEROS_GPU_ROUTER_SELFHEAL_SEC", "60"))
_LOCK = asyncio.Lock()

def _now() -> float: return time.time()
def _iso(ts: float | None = None) -> str: return datetime.fromtimestamp(ts or _now(), tz=timezone.utc).isoformat()
def _read() -> dict[str, Any]:
    try: return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception: return {"active": False, "history": []}
def _write(st: dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_FILE)

def _switch(profile: str, reason: str) -> dict[str, Any]:
    if DRY_RUN:
        return {"ok": True, "dry_run": True, "profile": profile, "reason": reason}
    try:
        return gpu_manager.switch_profile(profile, owner_approved=True, reason=reason)
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:240]}

def _expired(lease: dict[str, Any] | None) -> bool:
    return bool(lease and float(lease.get("expires_at") or 0) <= _now())

def _append_history(st: dict[str, Any], event: str, **data: Any) -> None:
    h = list(st.get("history") or [])
    h.append({"at": _iso(), "event": event, **data})
    st["history"] = h[-50:]


def _comfy_control(action: str) -> dict[str, Any]:
    if DRY_RUN: return {"ok": True, "dry_run": True, "action": action}
    if action not in {"start", "stop"}: return {"ok": False, "error": "invalid_action"}
    import subprocess
    try:
        proc = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", "ralfiia-amd", f"docker {action} inneros-comfyui-amd"], capture_output=True, text=True, timeout=45)
        return {"ok": proc.returncode == 0, "action": action, "detail": (proc.stderr or proc.stdout).strip()[:200]}
    except Exception as exc:
        return {"ok": False, "action": action, "error": type(exc).__name__}


def _docker_control(container: str, action: str) -> dict[str, Any]:
    if DRY_RUN: return {"ok": True, "dry_run": True, "action": action}
    import subprocess
    try:
        proc = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", "ralfiia-amd", f"docker {action} {container}"], capture_output=True, text=True, timeout=60)
        return {"ok": proc.returncode == 0, "action": action, "detail": (proc.stderr or proc.stdout).strip()[:160]}
    except Exception as exc:
        return {"ok": False, "action": action, "error": type(exc).__name__}

def _wait_comfy_ready(max_sec: int = 90) -> bool:
    import httpx
    deadline = _now() + max_sec
    while _now() < deadline:
        try:
            if httpx.get("http://192.168.1.5:8188/system_stats", timeout=4, trust_env=False).status_code == 200: return True
        except Exception: pass
        time.sleep(2)
    return False

def _wait_vllm_healthy(max_sec: int = 480) -> bool:
    deadline = _now() + max_sec
    tunnel_restart_attempted = False
    while _now() < deadline:
        health = gpu_manager.vllm_health()
        if health.get("local_tunnel"):
            return True
        if health.get("amd_direct") and not tunnel_restart_attempted:
            # vLLM is up on AMD but the Intel tunnel is stale. Restart only
            # the tunnel unit, never the model container, while waiting.
            tunnel_restart_attempted = True
            try:
                import subprocess
                subprocess.run(
                    ["systemctl", "--user", "restart", "inneros-amd-vllm-tunnel.service"],
                    capture_output=True, text=True, timeout=20,
                )
            except Exception:
                pass
        time.sleep(5)
    return False

async def _release_locked(st: dict[str, Any], reason: str, token: str | None = None) -> tuple[bool, dict[str, Any]]:
    lease = st.get("active_lease") if st.get("active") else None
    if not lease:
        st["active"] = False; _write(st); return True, {"ok": True, "already_released": True}
    if token is not None and not secrets.compare_digest(str(token), str(lease.get("token") or "")):
        return False, {"ok": False, "error": "invalid_lease_token"}
    # Free AMD VRAM held by ComfyUI/LTX before restarting vLLM.
    await asyncio.to_thread(_comfy_control, "stop")
    # Docker stop returns before the ROCm/KFD memory is always reclaimed.
    # Give the driver a short settle window so vLLM does not start into OOM.
    await asyncio.sleep(float(os.getenv("INNEROS_GPU_ROUTER_VRAM_SETTLE_SEC", "10")))
    res = await asyncio.to_thread(_switch, "ai_inference", f"lease_release:{lease.get('job_id')}:{reason}")
    if res.get("ok") and not DRY_RUN:
        # Never keep the video lease pinned while Qwen finishes loading.  The
        # R9700 can need several minutes to page in the 30B weights (the
        # allocator retries small allocations while the model is loading).
        # The GPU is already free of ComfyUI at this point; if vLLM is still
        # warming up, release the lease and let the watchdog/self-heal report
        # its health.  Holding the lease here used to make every following
        # acquire return 409 gpu_busy or time out.
        wait_s = int(float(os.getenv("INNEROS_GPU_ROUTER_VLLM_WAIT_SEC", "30")))
        healthy = await asyncio.to_thread(_wait_vllm_healthy, max(0, wait_s))
        res["vllm_healthy_after_restore"] = healthy
        if not healthy:
            res["vllm_restore_pending"] = True
    if not res.get("ok"):
        _append_history(st, "release_failed", job_id=lease.get("job_id"), reason=reason, result=res); _write(st)
        return False, {"ok": False, "error": "gpu_restore_failed", "detail": res}
    st["active"] = False; st["last_release"] = {"at": _iso(), "job_id": lease.get("job_id"), "reason": reason, "result": res}
    _append_history(st, "released", job_id=lease.get("job_id"), reason=reason, elapsed_sec=round(_now() - float(lease.get("acquired_at") or _now()), 2))
    _write(st); return True, {"ok": True, "released": True, "job_id": lease.get("job_id"), "reason": reason, "result": res}

async def acquire(request: web.Request) -> web.Response:
    try: body = await request.json() if request.can_read_body else {}
    except Exception: return web.json_response({"ok": False, "error": "invalid_json"}, status=400)
    job_id = str(body.get("job_id") or f"job_{secrets.token_hex(4)}")[:80]
    try: ttl = int(body.get("ttl_sec") or DEFAULT_TTL)
    except Exception: ttl = DEFAULT_TTL
    ttl = max(30, min(ttl, MAX_TTL))
    async with _LOCK:
        st = _read(); lease = st.get("active_lease") if st.get("active") else None
        if lease and not _expired(lease):
            # Idempotent acquire: a client whose first HTTP request timed out
            # while the router was still stopping vLLM/starting ComfyUI can
            # re-attach to the lease it already owns.  Batch/production jobs
            # use the same holder id for consecutive clips and reuse the warm
            # ComfyUI lease instead of paying a full model swap per clip.
            if bool(body.get("reuse")) and str(job_id) == str(lease.get("job_id") or ""):
                # Only reuse a warm lease if ComfyUI is actually alive.  After
                # an AMD reboot the lease file survives on Intel but the
                # container is stopped: blindly returning the old token made
                # the resumed job fail with comfyui_amd_no_disponible.
                comfy_alive = await asyncio.to_thread(_wait_comfy_ready, 2)
                if comfy_alive:
                    return web.json_response({"ok": True, "lease_token": lease.get("token"), "job_id": lease.get("job_id"), "expires_at": _iso(float(lease["expires_at"])), "ttl_sec": lease.get("ttl_sec"), "reused": True, "dry_run": DRY_RUN})
                _append_history(st, "stale_reuse_cleared", job_id=job_id, reason="comfyui_not_ready_after_reboot")
                st["active"] = False
                st.pop("active_lease", None)
                st["updated_at"] = _iso()
                _write(st)
                lease = None
            else:
                retry = max(1, int(float(lease["expires_at"]) - _now()))
                return web.json_response({"ok": False, "error": "gpu_busy", "holder": lease.get("job_id"), "retry_after_sec": retry, "expires_at": _iso(float(lease["expires_at"]))}, status=409, headers={"Retry-After": str(retry)})
        if lease and _expired(lease):
            ok, _ = await _release_locked(st, "stale_before_acquire")
            if not ok: return web.json_response({"ok": False, "error": "stale_restore_failed"}, status=503)
        res = await asyncio.to_thread(_switch, "video_production", f"lease_acquire:{job_id}")
        if not res.get("ok"):
            return web.json_response({"ok": False, "error": "gpu_pause_failed", "detail": res}, status=503)
        # Robust acquire: force vLLM stopped even if telemetry was transiently unavailable, then wait ComfyUI ready.
        res["vllm_forced_stop"] = await asyncio.to_thread(_docker_control, "inneros-vllm-qwen3-coder-30b-awq", "stop")
        res["comfyui"] = await asyncio.to_thread(_comfy_control, "start")
        ready = await asyncio.to_thread(_wait_comfy_ready, 90)
        res["comfyui_ready"] = ready
        if not ready:
            await asyncio.to_thread(_comfy_control, "stop")
            # Never leave Qwen down after a failed video acquire.  This path
            # also recreates a missing container from the versioned compose.
            res["vllm_restore"] = await asyncio.to_thread(gpu_manager.ensure_vllm_healthy)
            return web.json_response({"ok": False, "error": "comfyui_not_ready_after_acquire", "detail": res}, status=503)
        token = secrets.token_urlsafe(24); now = _now()
        lease = {"token": token, "job_id": job_id, "acquired_at": now, "expires_at": now + ttl, "ttl_sec": ttl, "dry_run": DRY_RUN}
        st.update({"active": True, "active_lease": lease, "updated_at": _iso(now)})
        _append_history(st, "acquired", job_id=job_id, ttl_sec=ttl, dry_run=DRY_RUN); _write(st)
        return web.json_response({"ok": True, "lease_token": token, "job_id": job_id, "expires_at": _iso(now + ttl), "ttl_sec": ttl, "dry_run": DRY_RUN, "gpu": res})

async def renew(request: web.Request) -> web.Response:
    try: body = await request.json()
    except Exception: return web.json_response({"ok": False, "error": "invalid_json"}, status=400)
    token = str(body.get("lease_token") or ""); add = int(body.get("extend_sec") or 120); add = max(30, min(add, MAX_TTL))
    async with _LOCK:
        st = _read(); lease = st.get("active_lease") if st.get("active") else None
        if not lease: return web.json_response({"ok": False, "error": "no_active_lease"}, status=404)
        if not secrets.compare_digest(token, str(lease.get("token") or "")): return web.json_response({"ok": False, "error": "invalid_lease_token"}, status=403)
        if _expired(lease): return web.json_response({"ok": False, "error": "lease_expired"}, status=409)
        lease["expires_at"] = min(float(lease["expires_at"]) + add, float(lease["acquired_at"]) + MAX_TTL)
        st["updated_at"] = _iso(); _write(st)
        return web.json_response({"ok": True, "job_id": lease.get("job_id"), "expires_at": _iso(float(lease["expires_at"]))})

async def release(request: web.Request) -> web.Response:
    try: body = await request.json()
    except Exception: return web.json_response({"ok": False, "error": "invalid_json"}, status=400)
    async with _LOCK:
        st = _read(); ok, res = await _release_locked(st, str(body.get("reason") or "client_release"), str(body.get("lease_token") or ""))
        return web.json_response(res, status=200 if ok else (403 if res.get("error") == "invalid_lease_token" else 503))

async def status(request: web.Request) -> web.Response:
    st = _read(); lease = st.get("active_lease") if st.get("active") else None
    payload = {"ok": True, "dry_run": DRY_RUN, "active": bool(lease and not _expired(lease)), "lease": None if not lease else {"job_id": lease.get("job_id"), "acquired_at": _iso(float(lease["acquired_at"])), "expires_at": _iso(float(lease["expires_at"])), "remaining_sec": max(0, int(float(lease["expires_at"]) - _now())), "expired": _expired(lease)}, "updated_at": st.get("updated_at"), "last_release": st.get("last_release"), "history_tail": (st.get("history") or [])[-5:]}
    return web.json_response(payload)

async def watchdog(app: web.Application):
    last_selfheal = 0.0
    while True:
        await asyncio.sleep(5)
        try:
            async with _LOCK:
                st = _read(); lease = st.get("active_lease") if st.get("active") else None
                if lease and _expired(lease):
                    released, _ = await _release_locked(st, "ttl_expired_watchdog")
                    if not released:
                        # Keep the lease marked active; retrying on the next
                        # tick is safer than starting vLLM over live video GPU.
                        continue
                # P0 self-heal: Qwen is the resident model.  Whenever there is
                # no active video lease and it is unhealthy (container removed,
                # crash, reboot before Docker restart), bring it back.  The
                # video lease path still owns the GPU while active.
                if DRY_RUN or SELFHEAL_SEC <= 0:
                    continue
                st = _read(); lease = st.get("active_lease") if st.get("active") else None
                if lease and not _expired(lease):
                    continue
                if _now() - last_selfheal < SELFHEAL_SEC:
                    continue
                last_selfheal = _now()
                health = await asyncio.to_thread(gpu_manager.vllm_health)
                if health.get("ok"):
                    if not health.get("local_tunnel"):
                        # vLLM is healthy on AMD but the Intel tunnel is stale;
                        # repair the tunnel without touching the model.
                        await asyncio.to_thread(_wait_vllm_healthy, 30)
                    continue
                res = await asyncio.to_thread(gpu_manager.ensure_vllm_healthy)
                local_ok = False
                if res.get("ok"):
                    local_ok = await asyncio.to_thread(_wait_vllm_healthy, 120)
                st = _read()
                _append_history(
                    st, "vllm_selfheal", ok=bool(res.get("ok") and local_ok),
                    result={k: res.get(k) for k in ("ok", "error", "recovered_by_compose", "elapsed_sec", "compose") if k in res},
                )
                _write(st)
        except Exception as exc:
            app["watchdog_error"] = type(exc).__name__

def create_app() -> web.Application:
    app = web.Application(); app.router.add_get("/healthz", lambda r: web.json_response({"ok": True, "service": "inneros-gpu-lease-router", "dry_run": DRY_RUN}))
    app.router.add_get("/status", status); app.router.add_post("/lease/acquire", acquire); app.router.add_post("/lease/renew", renew); app.router.add_post("/lease/release", release)
    async def _start(a): a["watchdog"] = asyncio.create_task(watchdog(a))
    async def _stop(a): a["watchdog"].cancel()
    app.on_startup.append(_start); app.on_cleanup.append(_stop); return app

if __name__ == "__main__":
    web.run_app(create_app(), host=HOST, port=PORT, print=lambda *a, **k: None)
