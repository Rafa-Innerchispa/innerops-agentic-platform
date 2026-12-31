"""Locate Muse Code CLI (Meta programming lane). Windows ships `muse.cmd`, not `muse.exe`.

Intel also has an unrelated `/usr/bin/muse` Qt sequencer (MusE) that SIGABRTs
without a display. Never treat that as Muse Code. Prefer `~/.local/bin/muse`
and require the `Muse Code` banner. `muse exec` must inherit QT_QPA_PLATFORM=offscreen
on Linux so the real CLI does not pick xcb.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


def muse_cli_argv(binary: str, *args: str) -> list[str]:
    """Windows CreateProcess cannot launch .cmd/.bat without cmd.exe."""
    bin_s = str(binary or "").strip()
    if not bin_s:
        return []
    if os.name == "nt" and bin_s.lower().endswith((".cmd", ".bat")):
        return ["cmd.exe", "/c", bin_s, *args]
    return [bin_s, *args]


def muse_exec_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Headless Linux: Muse Code works; MusE-audio xcb dies. Always set offscreen."""
    env = dict(base if base is not None else os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    home = str(Path.home() / ".local" / "bin")
    path = env.get("PATH") or os.defpath
    parts = [p for p in path.split(os.pathsep) if p]
    if home not in parts:
        env["PATH"] = os.pathsep.join([home, *parts])
    return env


def _probe_blob(path: str, *args: str, timeout: int = 12) -> str:
    try:
        proc = subprocess.run(
            muse_cli_argv(path, *args),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=muse_exec_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return f"{proc.stdout or ''}\n{proc.stderr or ''}"


def _is_muse_audio_sequencer(path: str, blob: str = "") -> bool:
    low = (path or "").replace("\\", "/").lower()
    text = blob or ""
    if "muse-seq.cfg" in text.lower() or "MusE 4." in text or "MusE 3." in text:
        return True
    if low.endswith("/usr/bin/muse") or low.endswith("/usr/local/bin/muse"):
        return "Muse Code" not in text
    return False


def _is_muse_code(path: str) -> bool:
    p = Path(path)
    if not p.is_file():
        return False
    blob = _probe_blob(str(p), "--version", timeout=8)
    if _is_muse_audio_sequencer(str(p), blob):
        return False
    return "Muse Code" in blob


def muse_cli_path() -> str:
    """Return the Muse Code binary if this host can actually run it; else empty."""
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
    explicit = os.getenv("INNEROS_MUSE_BIN", "").strip()
    ordered: list[str] = []
    if explicit:
        ordered.append(explicit)
    ordered.extend(
        str(p)
        for p in (
            home / ".local" / "bin" / "muse",
            home / "bin" / "muse",
            local_app / "Programs" / "muse" / "muse.cmd",
            local_app / "Programs" / "muse" / "muse.exe",
            local_app / "muse" / "muse.cmd",
            local_app / "muse" / "muse.exe",
        )
    )
    which = shutil.which("muse")
    if which:
        ordered.append(which)
    seen: set[str] = set()
    for cand in ordered:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        if _is_muse_code(cand):
            return cand
    return ""


def this_host_can_run_muse() -> bool:
    return bool(muse_cli_path())


def muse_meta_session(binary: str | None = None) -> dict[str, Any]:
    """Paid Muse needs Meta login or META_API_KEY. `muse usage --json` does not spend a turn."""
    path = (binary or muse_cli_path() or "").strip()
    if not path:
        return {"ok": False, "error": "muse_cli_missing"}
    try:
        proc = subprocess.run(
            muse_cli_argv(path, "usage", "--json"),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env=muse_exec_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": "muse_usage_failed", "detail": type(exc).__name__}
    blob = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    if "not logged in" in blob.lower():
        return {"ok": False, "error": "muse_not_logged_in"}
    data: Any = {}
    raw = (proc.stdout or "").strip()
    if raw:
        try:
            data = json.loads(raw.splitlines()[-1])
        except json.JSONDecodeError:
            data = {}
    if isinstance(data, dict) and data.get("allowance") is None and str(data.get("reason") or "") == "api_key":
        return {"ok": False, "error": "muse_not_logged_in", "reason": "api_key"}
    if proc.returncode != 0:
        return {"ok": False, "error": "muse_usage_failed", "detail": blob[-400:]}
    return {"ok": True, "allowance": data.get("allowance") if isinstance(data, dict) else None}


def this_host_can_run_paid_muse() -> bool:
    return bool(muse_meta_session().get("ok"))


def muse_exec_flags(
    task: dict | None = None,
    *,
    workspace: str,
    prompt: str,
    pinned_model: str = "",
    max_steps: str = "40",
    effort: str = "medium",
) -> list[str]:
    """Flags after `muse`. Echo rejects --reasoning-effort / --model."""
    provider_mode = muse_startup_provider(task)
    args = [
        "exec",
        "--json",
        "--workspace",
        str(workspace),
        "--worktree",
        "off",
        "--approval-mode",
        "never",
        "--trust-workspace",
        "--disable-request-user-input",
        "--provider",
        provider_mode,
    ]
    if provider_mode != "echo":
        args.extend(["--max-model-steps", str(max_steps or "40"), "--reasoning-effort", str(effort or "medium")])
        if pinned_model:
            args.extend(["--model", pinned_model])
    args.append(prompt)
    return args


def muse_startup_provider(task: dict | None = None) -> str:
    """echo = CLI wiring, no Meta API spend. meta = paid subscription."""
    row = dict(task or {})
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    explicit = str(
        payload.get("muse_provider")
        or os.getenv("INNEROS_META_OPS_PROVIDER", "")
        or ""
    ).strip().lower()
    if explicit in {"echo", "meta"}:
        return explicit
    blob = " ".join(
        str(x or "")
        for x in (row.get("title"), row.get("objective"), payload.get("intent"))
    ).lower()
    if any(m in blob for m in ("canario", "sin gasto extra", "no extra spend", "echo provider")):
        return "echo"
    if payload.get("no_external_spend") or payload.get("synthetic_canary"):
        return "echo"
    return "meta"
