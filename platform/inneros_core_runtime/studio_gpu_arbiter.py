"""Single AMD GPU arbiter: studio gpu_manager profiles delegate to gpu_switch when approved."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

_GPU_SWITCH = Path(__file__).resolve().parents[1] / "deploy" / "amd" / "gpu_switch.py"
_AMD_SSH = os.getenv("INNEROS_AMD_SSH_HOST", "ralfiia-amd").strip() or "ralfiia-amd"


def _profile_to_switch_mode(profile: str) -> str | None:
    prof = profile.strip().lower()
    if prof == "video_production":
        return "video"
    if prof in {"ai_inference", "hybrid_light", "automatic"}:
        return "chat"
    if prof == "image_production":
        return None
    return None


def local_gpu_switch_available() -> bool:
    return _GPU_SWITCH.is_file()


def gpu_switch_status() -> dict[str, Any]:
    """Read-only status from gpu_switch (local AMD) or SSH on Intel MCP host."""
    if local_gpu_switch_available():
        deploy = str(_GPU_SWITCH.parent)
        if deploy not in sys.path:
            sys.path.insert(0, deploy)
        try:
            import gpu_switch as gs  # type: ignore

            return {
                "ok": True,
                "source": "local_gpu_switch",
                "active_mode": gs.active_mode(),
                "state": gs.read_state(),
                "vram_free_gb": gs.vram_free_gb(),
                "jobs": gs.active_jobs(),
            }
        except Exception as exc:
            return {"ok": False, "source": "local_gpu_switch", "error": str(exc)}

    proc = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=3",
            _AMD_SSH,
            f"python3 {_GPU_SWITCH}",
            "status",
        ],
        capture_output=True,
        text=True,
        timeout=12,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "source": "ssh_gpu_switch",
            "error": (proc.stderr or proc.stdout or "ssh_status_failed").strip()[-500:],
        }
    return {"ok": True, "source": "ssh_gpu_switch", "raw": proc.stdout.strip()[-4000:]}


def request_amd_mode_switch(
    profile: str,
    *,
    owner_approved: bool,
    reason: str = "studio.gpu_profile.v1",
    actor: str = "capability_gateway",
) -> dict[str, Any]:
    """Invoke gpu_switch only with owner approval; never starts/stops without it."""
    if not owner_approved:
        return {"ok": True, "skipped": True, "reason": "owner_approval_required_for_gpu_switch"}

    mode = _profile_to_switch_mode(profile)
    if mode is None:
        return {"ok": True, "skipped": True, "reason": f"no_amd_mode_mapping_for_profile:{profile}"}

    if local_gpu_switch_available():
        deploy = str(_GPU_SWITCH.parent)
        if deploy not in sys.path:
            sys.path.insert(0, deploy)
        try:
            import gpu_switch as gs  # type: ignore

            if not gs._wait_for_jobs_drain(timeout_s=float(os.getenv("INNEROS_GPU_DRAIN_WAIT_S", "30"))):
                return {"ok": False, "error": "gpu_jobs_drain_timeout", "target_mode": mode}
            result = gs.switch(mode, reason=reason, actor=actor)
            return {"ok": bool(result.get("ok", True)), "source": "local_gpu_switch", "result": result}
        except Exception as exc:
            return {"ok": False, "source": "local_gpu_switch", "error": str(exc)}

    payload = json.dumps({"mode": mode, "reason": reason, "actor": actor})
    proc = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=4",
            _AMD_SSH,
            f"python3 {_GPU_SWITCH}",
            "switch",
            mode,
            "--reason",
            reason,
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "source": "ssh_gpu_switch",
            "target_mode": mode,
            "error": (proc.stderr or proc.stdout or "ssh_switch_failed").strip()[-800:],
            "hint": payload,
        }
    return {"ok": True, "source": "ssh_gpu_switch", "target_mode": mode, "raw": proc.stdout.strip()[-2000:]}