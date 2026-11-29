#!/usr/bin/env python3
"""Beszel alert -> Hermes webhook relay.

Waarom deze relay bestaat: Beszel stuurt notificaties via Shoutrrr. Shoutrrr kan
wel POSTen (generic://) maar niet HMAC-signeren, en de Hermes-webhook luistert
alleen op host-loopback (127.0.0.1:8644) met INSECURE_NO_AUTH voor Kuma. De
Beszel-hub draait in een brug-container en kan host-loopback niet bereiken.

Deze relay draait op de host (systemd) en bindt aan de docker-brug-gateway
(172.18.0.1) zodat alleen containers op sv01_default erbij kunnen:

  Beszel hub -> http://172.18.0.1:8650/hook/<token>? (shoutrrr generic://)
              -> relay: HMAC-SHA256("<ts>.<body>") -> 127.0.0.1:8644/webhooks/beszel-alerts

De <token> in het pad is een tweede slot op de deur (Shoutrrr kan geen
HMAC-headers berekenen). De payload wordt gelogd (journal) voor triage/debug.
"""
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN_HOST = os.environ.get("RELAY_LISTEN_HOST", "172.18.0.1")
LISTEN_PORT = int(os.environ.get("RELAY_LISTEN_PORT", "8650"))
PATH_TOKEN = os.environ["RELAY_PATH_TOKEN"]
FORWARD_URL = os.environ["RELAY_FORWARD_URL"]
SECRET = os.environ["HERMES_WEBHOOK_SECRET"].encode()
MAX_BODY = 256 * 1024


def forward(body: bytes, content_type: str):
    ts = str(int(time.time()))
    sig = hmac.new(SECRET, ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    req = urllib.request.Request(
        FORWARD_URL,
        data=body,
        method="POST",
        headers={
            "Content-Type": content_type or "application/json",
            "X-Webhook-Timestamp": ts,
            "X-Webhook-Signature-V2": sig,
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status, resp.read(500).decode("utf-8", "replace")


class Handler(BaseHTTPRequestHandler):
    server_version = "beszel-relay/1.0"

    def log_message(self, fmt, *args):  # noqa: A002 - basestate-naam
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)

    def _reply(self, code, msg):
        data = msg.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        if self.path.rstrip("/") == "/health":
            self._reply(200, "ok")
        else:
            self._reply(404, "not found")

    def do_POST(self):  # noqa: N802
        expected = f"/hook/{PATH_TOKEN}"
        if self.path.split("?")[0].rstrip("/") != expected:
            self._reply(404, "not found")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            self._reply(413, "bad length")
            return
        body = self.rfile.read(length)
        try:
            parsed = json.loads(body)
            print("[payload] %s" % json.dumps(parsed)[:2000], flush=True)
        except Exception:
            print("[payload-raw] %r" % body[:2000], flush=True)
        try:
            status, resp_body = forward(body, self.headers.get("Content-Type", ""))
        except urllib.error.HTTPError as e:
            detail = e.read(300).decode("utf-8", "replace")
            print("[forward] HTTP %s: %s" % (e.code, detail), flush=True)
            self._reply(502, "gateway %s" % e.code)
            return
        except Exception as e:  # noqa: BLE001
            print("[forward] error: %s" % e, flush=True)
            self._reply(502, "gateway unreachable")
            return
        print("[forward] HTTP %s: %s" % (status, resp_body.strip()), flush=True)
        self._reply(202 if 200 <= status < 300 else 502, "forwarded %s" % status)


def main():
    try:
        srv = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    except OSError as e:
        print("FATAL: kan niet binden op %s:%s (%s)" % (LISTEN_HOST, LISTEN_PORT, e), flush=True)
        return 1
    print("beszel-relay luistert op %s:%s -> %s" % (LISTEN_HOST, LISTEN_PORT, FORWARD_URL), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
