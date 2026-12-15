"""FlashOps demo server — real telemetry + measured inference lanes.

Stdlib only (runs on the AMD host without fastapi).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from service import fault, lanes, telemetry  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
RECEIPTS = Path(os.environ.get("FLASHOPS_RECEIPTS", ROOT / "receipts"))
RECEIPTS.mkdir(parents=True, exist_ok=True)

STATE: dict[str, object] = {
    "snapshot": None,
    "baseline": None,
    "runs": [],
    "approved": None,
    "remediation": None,
}


def _json_default(obj: object) -> str:
    return str(obj)


def _parse_hypothesis(text: str) -> dict:
    """Best-effort JSON extraction from model output."""
    t = text.strip()
    if "```" in t:
        for chunk in t.split("```"):
            c = chunk.strip()
            if c.startswith("json"):
                c = c[4:].strip()
            if c.startswith("{"):
                t = c
                break
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end == -1:
        return {"raw": text[:1200], "parse": "failed"}
    try:
        return json.loads(t[start : end + 1])
    except Exception:
        return {"raw": text[:1200], "parse": "invalid_json"}


class Handler(BaseHTTPRequestHandler):
    server_version = "FlashOps/0.2"

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: object) -> None:
        self._send(code, json.dumps(payload, default=_json_default).encode(), "application/json")

    def _read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/snapshot":
            base = STATE.get("baseline") or STATE.get("snapshot")
            snap = telemetry.collect(baseline=base)
            STATE["snapshot"] = snap
            self._json(200, snap)
        elif path == "/api/state":
            self._json(
                200,
                {
                    "runs": STATE["runs"],
                    "approved": STATE["approved"],
                    "lanes": {
                        "local_model": lanes.LOCAL_MODEL,
                        "nexus_model": lanes.NEXUS_MODEL,
                        "nexus_key": bool(os.environ.get("FIREWORKS_API_KEY")),
                    },
                },
            )
        elif path == "/api/fault":
            self._json(200, fault.status())
        elif path == "/api/receipts":
            files = sorted(RECEIPTS.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            self._json(200, [{"name": f.name, "size": f.stat().st_size} for f in files[:20]])
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/correlate":
            body = self._read_json()
            lane = body.get("lane", "both")
            snap = STATE.get("snapshot") or telemetry.collect(baseline=STATE.get("baseline"))
            STATE["snapshot"] = snap
            prompt = lanes.build_prompt(snap)
            runs: list[dict] = []
            if lane in ("local", "both"):
                r = lanes.lane_local(prompt)
                r["hypothesis"] = _parse_hypothesis(r.get("text", ""))
                runs.append(r)
            if lane in ("nexus", "both"):
                r = lanes.lane_nexus(prompt)
                r["hypothesis"] = _parse_hypothesis(r.get("text", ""))
                runs.append(r)

            STATE["runs"] = runs
            self._json(200, {"snapshot": snap, "runs": runs, "prompt_chars": len(prompt)})

        elif path == "/api/inject":
            base = telemetry.collect()
            STATE["baseline"] = base
            info = fault.start()
            time.sleep(6.0)
            snap = telemetry.collect(baseline=base)
            STATE["snapshot"] = snap
            self._json(200, {"fault": info, "baseline": base, "snapshot": snap})

        elif path == "/api/remediate":
            body = self._read_json()
            before = telemetry.collect(baseline=STATE.get("baseline"))
            free_before = fault.disk_free_gb()
            stopped = fault.stop()
            time.sleep(4.0)
            after = telemetry.collect(with_cpu=True)
            free_after = fault.disk_free_gb()
            critical_before = sum(1 for a in before["alerts"] if a["severity"] == "critical")
            critical_after = sum(1 for a in after["alerts"] if a["severity"] == "critical")
            verified = (critical_after == 0) and (
                free_after > free_before or critical_before > 0
            )
            STATE["baseline"] = None
            receipt = {
                "receipt_id": hashlib.sha256(f"remediate-{time.time()}".encode()).hexdigest()[:16],
                "at": time.time(),
                "by": body.get("by", "operator"),
                "action": "stop_fault_injection",
                "stopped": stopped,
                "before": {
                    "load1": before["metrics"]["load1"],
                    "cpu_pct": before["metrics"].get("cpu_pct"),
                    "disk_pct": before["metrics"]["disk"]["pct"],
                    "free_gb": free_before,
                    "alerts": len(before["alerts"]),
                    "critical": critical_before,
                },
                "after": {
                    "load1": after["metrics"]["load1"],
                    "cpu_pct": after["metrics"].get("cpu_pct"),
                    "disk_pct": after["metrics"]["disk"]["pct"],
                    "free_gb": free_after,
                    "alerts": len(after["alerts"]),
                    "critical": critical_after,
                },
                "verified": bool(verified),
                "post_snapshot": after,
            }
            out = RECEIPTS / f"remediation-{receipt['receipt_id']}.json"
            out.write_text(json.dumps(receipt, indent=2, default=str), encoding="utf-8")
            STATE["remediation"] = receipt
            self._json(200, receipt)

        elif path == "/api/approve":
            body = self._read_json()
            runs = STATE.get("runs") or []
            if not runs:
                self._json(409, {"error": "no correlated run to approve"})
                return
            chosen = body.get("lane") or runs[0]["lane"]
            run = next((r for r in runs if r["lane"] == chosen), runs[0])
            receipt = {
                "receipt_id": hashlib.sha256(
                    f"{time.time()}-{chosen}".encode()
                ).hexdigest()[:16],
                "approved_at": time.time(),
                "approved_by": body.get("by", "operator"),
                "host": (STATE.get("snapshot") or {}).get("host"),
                "lane": run["lane"],
                "model": run.get("model"),
                "latency_s": run.get("latency_s"),
                "tok_per_s": run.get("tok_per_s"),
                "hypothesis": run.get("hypothesis") or run.get("hypothesis"),
                "snapshot_digest": hashlib.sha256(
                    json.dumps(STATE.get("snapshot"), default=str, sort_keys=True).encode()
                ).hexdigest()[:16],
                "decision": "approved",
                "policy": "human-in-the-loop required before any host mutation",
            }
            out = RECEIPTS / f"approved-{receipt['receipt_id']}.json"
            out.write_text(json.dumps(receipt, indent=2, default=str), encoding="utf-8")
            STATE["approved"] = receipt
            self._json(200, receipt)
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[flashops] {fmt % args}", flush=True)


def serve() -> None:
    host = os.environ.get("FLASHOPS_HOST", "0.0.0.0")
    port = int(os.environ.get("FLASHOPS_PORT", "8791"))
    print(f"FlashOps live demo on http://{host}:{port}", flush=True)
    print(f"receipts dir: {RECEIPTS}", flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    serve()
