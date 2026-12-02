#!/usr/bin/env python3
"""Ansible Vault tool — encrypt/decrypt through the ansible-vault CLI.

Stateless stdlib HTTP server: no storage, no request bodies in the logs.
The passphrase lives only in a 0600 temp file inside tmpfs for the duration
of one subprocess call, then it is gone.

API (compatible with the shape used by fbraz3/ansible-vault-tool):
  POST /api  {"action":"encrypt"|"decrypt","content":"...","passphrase":"...","vault_id":"optional"}
             -> {"status":"success","result":"...","msg":"..."}
             -> {"status":"fail","msg":"..."}
  GET  /health -> "OK"
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

MAX_BYTES = int(os.environ.get("VAULT_MAX_BYTES", 5 * 1024 * 1024))
MAX_PASS = 4096
TIMEOUT = 60
VAULT_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$")

STATIC_TYPES = {
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
}

HEADERS_BASE = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; "
        "connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'none'"
    ),
}


class VaultError(Exception):
    pass


def _clean_stderr(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    msg = lines[-1] if lines else "ansible-vault gaf een fout"
    lowered = msg.lower()
    if "decrypt" in lowered and ("failed" in lowered or "invalid" in lowered):
        return "Decryptie mislukt — verkeerd wachtwoord of geen geldige vault-tekst."
    if "unhexlify" in lowered or "vault format" in lowered:
        return "Geen geldige Ansible Vault-tekst (verwacht een blok dat met $ANSIBLE_VAULT begint)."
    if "not vault encrypted data" in lowered:
        return "Geen geldige Ansible Vault-tekst (verwacht een blok dat met $ANSIBLE_VAULT begint)."
    if "already encrypted" in lowered:
        return "De inhoud is al versleuteld — gebruik Ontsleutelen."
    if "vault password" in lowered and "must be" in lowered:
        return "Geen (geldige) passphrase opgegeven."
    # keep it short and free of temp paths
    return msg.replace(BASE_DIR, "").replace("ERROR! ", "")[:300]


def vault_run(action: str, content: str, passphrase: str, vault_id: str | None) -> str:
    if shutil.which("ansible-vault") is None:
        raise VaultError("ansible-vault is niet geïnstalleerd in deze container")

    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": "/tmp",
        "TMPDIR": "/tmp",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "ANSIBLE_NOCOLOR": "1",
        "ANSIBLE_LOCAL_TEMP": "/tmp",
        "PAGER": "cat",
    }

    with tempfile.TemporaryDirectory(prefix="avt-", dir="/tmp") as tmpdir:
        pwfile = os.path.join(tmpdir, "pass")
        fd = os.open(pwfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(passphrase + "\n")
        ident = f"{vault_id}@{pwfile}" if vault_id else pwfile
        cmd = [
            "ansible-vault",
            action,
            "--vault-id",
            ident,
            "--output",
            "-",
            "-",
        ]
        try:
            proc = subprocess.run(
                cmd,
                input=content.encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=TIMEOUT,
                env=env,
                cwd=tmpdir,
            )
        except subprocess.TimeoutExpired:
            raise VaultError("ansible-vault reageerde niet binnen de tijdslimiet")
        finally:
            try:
                os.unlink(pwfile)
            except OSError:
                pass

    if proc.returncode != 0:
        raise VaultError(_clean_stderr(proc.stderr))
    return proc.stdout.decode("utf-8")


def handle_api(payload: dict) -> dict:
    action = str(payload.get("action", "")).strip().lower()
    content = payload.get("content")
    passphrase = payload.get("passphrase")
    vault_id = payload.get("vault_id") or None

    if action not in ("encrypt", "decrypt"):
        return {"status": "fail", "msg": "action moet 'encrypt' of 'decrypt' zijn."}
    if not isinstance(content, str) or not content.strip():
        return {"status": "fail", "msg": "Geen inhoud opgegeven."}
    if not isinstance(passphrase, str) or not passphrase:
        return {"status": "fail", "msg": "Geen passphrase opgegeven."}
    if len(passphrase) > MAX_PASS:
        return {"status": "fail", "msg": "Passphrase is te lang."}
    if vault_id is not None:
        if not isinstance(vault_id, str) or not VAULT_ID_RE.match(vault_id):
            return {"status": "fail", "msg": "vault-id mag alleen a-z, A-Z, 0-9, _ en - bevatten."}

    try:
        result = vault_run(action, content, passphrase, vault_id)
    except VaultError as exc:
        return {"status": "fail", "msg": str(exc)}
    except Exception:  # noqa: BLE001 - never leak internals to the client
        return {"status": "fail", "msg": "Interne fout bij het uitvoeren van ansible-vault."}

    msg = "Versleuteld." if action == "encrypt" else "Ontsleuteld."
    return {"status": "success", "result": result, "msg": msg}


class Handler(BaseHTTPRequestHandler):
    server_version = "ansible-vault-tool"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    # --- helpers -------------------------------------------------------
    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None,
              close: bool = False) -> None:
        self.send_response(status)
        for key, value in HEADERS_BASE.items():
            self.send_header(key, value)
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        if close:
            # body not (fully) read -> keep-alive would desync the connection
            self.close_connection = True
            self.send_header("Connection", "close")
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj: dict, close: bool = False) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", close=close)

    def _file(self, path: str, ctype: str) -> None:
        try:
            with open(path, "rb") as fh:
                body = fh.read()
        except OSError:
            self._send(404, b"not found\n", "text/plain; charset=utf-8")
            return
        self._send(200, body, ctype)

    def log_message(self, format: str, *args) -> None:  # no bodies, no query strings
        print("%s %s" % (self.address_string(), format % args), flush=True)

    # --- routes --------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._file(os.path.join(BASE_DIR, "index.html"), "text/html; charset=utf-8")
        elif path == "/health":
            self._send(200, b"OK\n", "text/plain; charset=utf-8")
        elif path in STATIC_TYPES:
            name, ctype = STATIC_TYPES[path]
            self._file(os.path.join(STATIC_DIR, name), ctype)
        else:
            self._send(404, b"not found\n", "text/plain; charset=utf-8")

    do_HEAD = do_GET

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] != "/api":
            self._send(404, b"not found\n", "text/plain; charset=utf-8")
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            self._json(400, {"status": "fail", "msg": "Lege request."}, close=True)
            return
        if length > MAX_BYTES:
            self._json(413, {"status": "fail",
                             "msg": "Inhoud te groot (max %d MB)." % (MAX_BYTES // (1024 * 1024))},
                       close=True)
            return

        raw = self.rfile.read(length)
        ctype = (self.headers.get("Content-Type") or "").lower()
        try:
            if "application/json" in ctype:
                payload = json.loads(raw.decode("utf-8"))
            else:
                # also accept a plain form post
                from urllib.parse import parse_qs
                payload = {k: v[0] for k, v in parse_qs(raw.decode("utf-8")).items()}
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"status": "fail", "msg": "Ongeldige request-body."})
            return

        self._json(200, handle_api(payload))


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    print("ansible-vault tool listening on :%d" % port, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
