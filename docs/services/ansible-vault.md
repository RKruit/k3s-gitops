---
title: Ansible Vault tool
type: service
description: "Self-hosted encrypt/decrypt UI + JSON API on vault.oostrandpark.com, wrapping the ansible-vault CLI — no storage, no request logging."
related: [services/caddy.md, services/authelia.md, services/uptime-kuma.md]
---

# Ansible Vault tool — vault.oostrandpark.com

A small self-hosted alternative to online vault tools such as
`fbraz3/ansible-vault-tool`: paste text (or load a file), give the passphrase,
get an `$ANSIBLE_VAULT` block back — and the reverse. Everything is computed by
the real `ansible-vault` CLI inside the container, so the output is byte-for-byte
what Ansible itself produces and decrypts.

## UI

Light card layout with the purple gradient of the online tool it was modelled on,
but fully self-hosted (no CDN, no webfonts — the page is three static files, CSP
`default-src 'none'`). Tekst/Bestand tabs (drag-and-drop or click, 5 MB), passphrase
with show/hide, an "Geavanceerd" section for `vault-id` and the trailing-newline
toggle, and a result panel with copy/download. `Ctrl+Enter` encrypts,
`Ctrl+Shift+Enter` decrypts.

## Wiring

- Service `vault` in `sv01/compose/docker-compose.yml`, built from
  `sv01/compose/vault/` (image tag `sv01-vault-tool`, `python:3.13-slim` +
  `ansible-core==2.20.1`). No published ports: Caddy reaches `vault:8080` on the
  compose-default network.
- Route `vault.oostrandpark.com` → `vault:8080` behind the `(authelia)`
  forward_auth snippet, like every other UI route.
- The app itself is a single stdlib `http.server` (`app.py`) with three static
  files (`index.html`, `static/app.js`, `static/style.css`) — no framework, no
  template engine, nothing to keep up to date but `ansible-core`.
- Stateless: no volumes, no database, no NFS. Nothing survives a request except
  the answer.
- Image updates: excluded from the daily `sv01-image-update` timer (build-only
  image, no registry tag to pull); rebuild with a push or
  `docker compose build vault`. `ansible-core` is pinned in the Dockerfile —
  bump it there.

## Security model

- **No storage, no logs of payloads.** The request body is never written
  anywhere; the access log records method + path + status only.
- The passphrase is written to a `0600` file inside a per-request
  `TemporaryDirectory` on **tmpfs** (`/tmp`, 32 MB), used via
  `--vault-id <label>@<file>` / `--vault-password-file`, and deleted right after
  the subprocess exits.
- Container hardening: `read_only` rootfs, `tmpfs /tmp`, `cap_drop: [ALL]`,
  `no-new-privileges`, runs as uid 1000, no volumes, no docker socket.
- HTTP hardening: `Cache-Control: no-store`, strict CSP (`default-src 'none'`,
  only self-hosted JS/CSS), `X-Frame-Options: DENY`, `nosniff`, `no-referrer`.
- Access is behind Authelia SSO (one account, `rkruit`). The API is *not*
  separately token-protected — anyone who gets through the SSO wall can use it,
  which is the point of the wall. Do not expose a bypass route.
- Limits: request body ≤ 5 MB (`VAULT_MAX_BYTES`), passphrase ≤ 4096 chars,
  `vault-id` must match `^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$` (no path traversal
  into the password-file spec), 60 s subprocess timeout.

## API

`POST /api` with JSON (a form-encoded body is also accepted):

```bash
curl -s https://vault.oostrandpark.com/api \
  -H 'Content-Type: application/json' \
  -d '{"action":"encrypt","content":"db_password: hunter2\n","passphrase":"…"}'
```

```json
{"status":"success","result":"$ANSIBLE_VAULT;1.1;AES256\n…","msg":"Versleuteld."}
```

- `action`: `encrypt` or `decrypt` (required)
- `content`: the text to process (required)
- `passphrase`: the vault password (required)
- `vault_id`: optional label; adds `;1.2;<label>;AES256` to the header so
  Ansible picks it up with `--vault-id <label>`. Without it you get the classic
  `1.1` block.
- Failures return `{"status":"fail","msg":"…"}` with HTTP 200 (same shape as the
  tool this was modelled on), so scripts should check `status`, not the code.
- `GET /health` → `OK` (used by the container healthcheck and Uptime Kuma).

CLI round-trip check from sv01:

```bash
printf 'pw\n' > /tmp/pw && chmod 600 /tmp/pw
curl -s https://vault.oostrandpark.com/api -H 'Content-Type: application/json' \
  -d '{"action":"encrypt","content":"a: 1\n","passphrase":"pw"}' \
  | python3 -c 'import json,sys;print(json.load(sys.stdin)["result"],end="")' > /tmp/a.vault
ansible-vault decrypt --vault-password-file /tmp/pw /tmp/a.vault   # prints a: 1
```

## DNS and verification

- LAN: unbound entry `vault.oostrandpark.com → 192.168.1.10` (Robert adds DNS
  manually). Public zone: whatever record Robert wants — Caddy issues the cert
  via DNS-01, so no public A record is required for a working certificate.
- Verify from sv01 without touching DNS:
  `curl -sk --resolve vault.oostrandpark.com:443:192.168.1.10 -o /dev/null -w '%{http_code}\n' https://vault.oostrandpark.com/health`
  → `200` (the XFF bypass for 192.168.1.10), and
  `curl -sk --resolve vault.oostrandpark.com:443:127.0.0.1 -o /dev/null -w '%{http_code}\n' https://vault.oostrandpark.com/`
  → `302` (the SSO wall).

## Monitoring

Kuma monitor "Ansible Vault" (http, `https://vault.oostrandpark.com/health`,
accepted `200-299` + `302-302` for the wall) lives in
`sv01/scripts/kuma-add-monitors.py`; add it only after the DNS entry exists.
Container healthcheck (image-level, `/health` on loopback) + `autoheal` label
handle restarts.
