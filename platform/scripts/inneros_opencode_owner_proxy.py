#!/usr/bin/env python3
"""Loopback-safe reverse proxy for OpenCode with owner bearer gate (LAN private).

OpenCode listens on 127.0.0.1 only. This proxy may bind LAN (:8788) after token check.
Secrets: INNEROS_OPENCODE_OWNER_TOKEN (vault-materialized env file, never prompts).
"""

from __future__ import annotations

import argparse
import http.client
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

UPSTREAM = os.getenv("INNEROS_OPENCODE_UPSTREAM", "http://127.0.0.1:8787").rstrip("/")
OWNER_TOKEN = os.getenv("INNEROS_OPENCODE_OWNER_TOKEN", "").strip()
BIND_HOST = os.getenv("INNEROS_OPENCODE_PROXY_BIND", "192.168.1.4")
BIND_PORT = int(os.getenv("INNEROS_OPENCODE_PROXY_PORT", "8788"))

_upstream = urlparse(UPSTREAM)


def _authorized(handler: BaseHTTPRequestHandler) -> bool:
    if not OWNER_TOKEN:
        return False
    auth = handler.headers.get("Authorization", "")
    if auth.startswith("Bearer ") and auth[7:].strip() == OWNER_TOKEN:
        return True
    return handler.headers.get("X-InnerOS-Owner-Token", "").strip() == OWNER_TOKEN


class ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: object) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _proxy(self) -> None:
        if not _authorized(self):
            body = b'{"error":"unauthorized"}'
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        conn = http.client.HTTPConnection(_upstream.hostname, _upstream.port or 80, timeout=300)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")}
        conn.request(self.command, self.path, body=body or None, headers=headers)
        resp = conn.getresponse()
        self.send_response(resp.status)
        for key, val in resp.getheaders():
            if key.lower() in ("transfer-encoding", "connection"):
                continue
            self.send_header(key, val)
        payload = resp.read()
        if "Content-Length" not in {k for k, _ in resp.getheaders()}:
            self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
        conn.close()

    def do_GET(self) -> None:
        self._proxy()

    def do_POST(self) -> None:
        self._proxy()

    def do_PUT(self) -> None:
        self._proxy()

    def do_PATCH(self) -> None:
        self._proxy()

    def do_DELETE(self) -> None:
        self._proxy()

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-InnerOS-Owner-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.end_headers()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="print bind plan and exit")
    args = ap.parse_args()
    if args.check:
        print(
            {
                "upstream": UPSTREAM,
                "bind": f"{BIND_HOST}:{BIND_PORT}",
                "token_configured": bool(OWNER_TOKEN),
            }
        )
        return 0 if OWNER_TOKEN else 2
    if not OWNER_TOKEN:
        print("INNEROS_OPENCODE_OWNER_TOKEN unset", file=sys.stderr)
        return 2
    httpd = ThreadingHTTPServer((BIND_HOST, BIND_PORT), ProxyHandler)
    httpd.daemon_threads = True
    print(f"inneros opencode owner proxy on {BIND_HOST}:{BIND_PORT} -> {UPSTREAM}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())