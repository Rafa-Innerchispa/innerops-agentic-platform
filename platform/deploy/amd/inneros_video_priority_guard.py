#!/usr/bin/env python3
"""InnerOS video priority guard (AMD 1.5).

The AMD host has only 30 GB RAM and its swap file lives on the 1.8 TB HDD
(/home/rlopez/data).  A concurrent Mongo restore (mongorestore) on that same
HDD + swap pressure made a cold Wan model load take >20 min.  While the
CreatorCore ComfyUI container is running (video lease active) this guard
temporarily SIGSTOPs heavy maintenance processes and SIGCONTs them as soon as
ComfyUI stops.  Reversible: no data is discarded and PIDs are verified by
starttime before resuming.
"""
import os, signal, subprocess, time
from pathlib import Path

CONTAINER = os.getenv("INNEROS_VIDEO_PRIORITY_CONTAINER", "inneros-comfyui-amd")
TARGETS = tuple(x.strip() for x in os.getenv("INNEROS_VIDEO_PRIORITY_TARGETS", "mongorestore").split(",") if x.strip())
STATE = Path("/run/user/%d/inneros-video-priority-paused.txt" % os.getuid())
LOG = Path("/home/rlopez/data/ralfia/creatorcore_storage/manifests/video_priority_guard.log")
LOG.parent.mkdir(parents=True, exist_ok=True)
paused = {}


def log(msg):
    line = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + msg
    try:
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def video_active():
    try:
        r = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER], capture_output=True, text=True, timeout=8)
        return r.stdout.strip() == "true"
    except Exception:
        return False


def starttime(pid):
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
        return raw.rsplit(") ", 1)[1].split()[19]
    except Exception:
        return None


def candidates():
    out = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            comm = Path(f"/proc/{pid}/comm").read_text().strip()
        except Exception:
            continue
        if comm in TARGETS:
            st = starttime(pid)
            if st is not None:
                out[pid] = st
    return out


def save_state():
    try:
        STATE.write_text("\n".join(f"{p} {s}" for p, s in paused.items()), encoding="utf-8")
    except Exception:
        pass


def main():
    log("guard started container=%s targets=%s" % (CONTAINER, ",".join(TARGETS)))
    while True:
        try:
            active = video_active()
            cur = candidates()
            if active:
                for pid, st in cur.items():
                    if pid not in paused:
                        try:
                            os.kill(pid, signal.SIGSTOP)
                            paused[pid] = st
                            log(f"paused pid={pid} start={st} (video active)")
                        except Exception as exc:
                            log(f"pause failed pid={pid}: {exc}")
                save_state()
            else:
                for pid, st in list(paused.items()):
                    if cur.get(pid) == st:
                        try:
                            os.kill(pid, signal.SIGCONT)
                            log(f"resumed pid={pid} start={st} (video idle)")
                        except Exception as exc:
                            log(f"resume failed pid={pid}: {exc}")
                    paused.pop(pid, None)
                save_state()
        except Exception as exc:
            log(f"loop error: {type(exc).__name__}: {exc}")
        time.sleep(3)


if __name__ == "__main__":
    main()
