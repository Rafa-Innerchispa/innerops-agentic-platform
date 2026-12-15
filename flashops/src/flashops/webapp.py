from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from flashops.correlate import correlate_local
from flashops.models import IncidentHypothesis
from flashops.synthetic import burst_scenario

STATIC = Path(__file__).resolve().parent.parent / "static"
_state: dict[str, IncidentHypothesis | None] = {"incident": None}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/":
            page = (STATIC / "index.html").read_bytes()
            self._send(200, page, "text/html; charset=utf-8")
        elif path == "/api/current":
            inc = _state["incident"]
            payload = inc.to_receipt() if inc else {"status": "no_incident"}
            body = json.dumps(payload).encode()
            self._send(200, body, "application/json")
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/incident":
            events = burst_scenario()
            _state["incident"] = correlate_local(events)
            body = json.dumps(_state["incident"].to_receipt()).encode()
            self._send(200, body, "application/json")
        elif path == "/api/approve":
            inc = _state["incident"]
            if not inc:
                self._send(409, json.dumps({"error": "no incident"}).encode(), "application/json")
                return
            receipt = inc.to_receipt()
            receipt["human_approved"] = True
            out = Path("receipts/ui-approved.json")
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
            self._send(200, json.dumps(receipt).encode(), "application/json")
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, fmt: str, *args: object) -> None:  # quiet
        pass


def serve(host: str = "127.0.0.1", port: int = 8790) -> None:
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"FlashOps demo UI: http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    serve()
