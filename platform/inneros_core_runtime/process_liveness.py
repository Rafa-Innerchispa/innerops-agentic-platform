"""Portable PID liveness — `/proc` is Linux-only and lied on Windows Muse workers."""

from __future__ import annotations

import os


def pid_alive(pid: int) -> bool:
    try:
        n = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if n <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, n)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return int(code.value) == STILL_ACTIVE
                return True
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    return os.path.exists(f"/proc/{n}")
