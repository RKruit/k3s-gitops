---
title: Authelia
type: service
description: "SSO provider on auth.oostrandpark.com: one account behind Caddy forward_auth on every UI route, XFF-based Kuma bypass, OIDC live for Beszel."
related: [services/caddy.md, runbooks/caddy-new-site.md, services/uptime-kuma.md, infra/secrets.md]
---

# Authelia — SSO provider

`authelia/authelia:4.39.28` on sv01 — single sign-on for every Caddy-served UI. One account (`rkruit`, in the git users-file), password login, Caddy `forward_auth` in front of each route. The OIDC identity-provider is **live** and Beszel already logs in through it (Komodo follows the same pattern later).

| What | Where |
|---|---|
| Portal | https://auth.oostrandpark.com (Caddy → `authelia:9091`) |
| Config | `sv01/compose/authelia/configuration.yml` + `users_database.yml` (git) |
| Secrets | `/srv/sv01-secrets/authelia.env` (`AUTHELIA_*`; the rkruit password lives here as a comment) |
| Password hash | `users_database.yml` (argon2id, regenerate via `authelia crypto hash generate argon2`) |
| Storage | local volume `authelia-data` on purpose — sqlite + network storage = locking-corruption risk (same call as Komodo's mongo) |
| Sessions | in-memory — **a restart of sv01-authelia means every client re-logs once**; no Redis on purpose |
| Admin UI | https://authelia.oostrandpark.com (LAN, achter SSO) — break-glass: http://192.168.1.10:9092 |

## Admin UI (community PoC, LAN only)

`romekd/authelia-admin` (github.com/ShlomiD83/Authelia-Admin) — a web UI over the *file* backend: users, passwords (argon2id), `configuration.yml` with validation + diff, backups, 2FA reset.

Two ways in, on purpose:

- **https://authelia.oostrandpark.com** — Caddy route (`authelia-admin:8080`), Let's Encrypt via DNS-01, and behind the Authelia `forward_auth` wall like the other UIs. The hostname has **no public DNS record**: LAN clients only (Unbound host override → 192.168.1.10).
- **http://192.168.1.10:9092** — the published LAN port, outside Caddy and outside SSO. This is the break-glass path: if an edit in the panel breaks Authelia itself, the SSO wall would lock the hostname out, but this port still works. `COOKIE_SECURE` stays `false` so that http fallback can hold a session.

- Container `sv01-authelia-admin`, image `romekd/authelia-admin:latest`, published on `192.168.1.10:9092` only.
- Mounts `sv01/compose/authelia` **read-write** at `/config` (that folder is the git checkout) and a small volume `authelia-admin-data` at `/data` for the audit log and admin passkeys.
- Admin credentials: `/srv/sv01-secrets/authelia-admin.env` (`ADMIN_USER`, `SECRET_KEY`); the password hash is in `/srv/sv01-secrets/authelia-admin-hash.txt` because **Compose interpolates `$` in `env_file` values** and mangles a raw argon2 hash — pass it via `ADMIN_PASSWORD_HASH_FILE`.
- Data written by the app: `backups/` inside the config folder is gitignored; the app rewrites `users_database.yml` in its own canonical form (comments are dropped on save).
- **Git discipline:** an edit in the UI only lands in the working tree. Commit and push it — the timer/sync service does `git pull --ff-only`, so an uncommitted local edit is what breaks the sync.
- `authentication_backend.file.watch: true` in `configuration.yml` makes a saved user/hash effective immediately (verified: a user created in the UI could log in at the portal without a restart, and was rejected again right after deletion).
- The config editor may report missing secrets (jwks/OIDC) because the OIDC provider block lives outside git and is not mounted here — "Save anyway" is fine for non-OIDC edits.
- 2FA resets / DB backups need the sqlite file, which lives in the `authelia-data` volume and is not mounted into this container — those two features are not wired up in this PoC.

## How protection works

- `sv01/compose/Caddyfile`: snippet `(authelia)` = Caddy `forward_auth` → `/api/authz/forward-auth` (`copy_headers Remote-User Remote-Groups Remote-Name Remote-Email`). Every protected site does `import authelia` before `reverse_proxy`.
- Authelia ACL: `default_policy: one_factor` — password wall for anything under `*.oostrandpark.com`, finer rules go under `access_control.rules`.
- `hooks.oostrandpark.com` is **not** behind Authelia: it bypasses Caddy entirely (CF tunnel → host receiver on :9100) and GitHub webhooks cannot do a browser login.
- Route naming note: Caddy snippet imports are WITHOUT parens (`import authelia`); `import (authelia)` is parsed as a file import and fails validation.

## Uptime Kuma rides through

Kuma's hostname-monitors (Komodo, todo, beszel, docs, homepage, it-tools) run host-net from 192.168.1.10. Caddy forwards the real client IP as `X-Forwarded-For`, Authelia honors it, and an ACL rule (`domain_regex: '\.oostrandpark\.com$'` + `networks: ['192.168.1.10']` + `bypass`) lets those checks through unauthenticated. Verified in a smoke test: XFF=192.168.1.10 → 200 (bypass), without XFF → 302 to the portal. Rogue XFF presented directly to the raw :9091 LAN port yields at most an empty 200 from the authz endpoint (no app response), and the portal itself stays password-gated.

## OIDC — live (Beszel uses it)

Configured on 2026-10-27 for Beszel's login button; Komodo can follow the same pattern later.

- The provider block (`jwks` + `clients`) deliberately sits **outside git**: `/srv/sv01-secrets/authelia-oidc.yml`, bind-mounted read-only and loaded as a second `--config` file (compose `command`).
- `jwks` = RSA-2048 RS256 key (key_id `sv01rsa`). Validation confirmed 4.39 requires an explicit `jwks` **and** at least one real client — no auto-generated JWKS.
- The `oidc.hmac_secret` env override uses the single-underscore spelling `AUTHELIA_IDENTITY_PROVIDERS_OIDC_HMAC_SECRET`; the double-underscore variant is rejected as "not expected" (both tested).
- `client_secret` is stored argon2-hashed (4.39 warns on plaintext); the plaintext for the app side lives in `/srv/sv01-secrets/beszel-oidc-client.env`.
- Client `beszel`: redirect URI `https://beszel.oostrandpark.com/api/oauth2-redirect`, scopes `openid profile email`, policy one_factor.
- Smoke check: `curl https://auth.oostrandpark.com/.well-known/openid-configuration` (unauthenticated).
- Clients live: `beszel` (redirect `https://beszel.oostrandpark.com/api/oauth2-redirect`, popup flow) and `komodo` (redirect `https://komodo.oostrandpark.com/auth/oidc/callback`, full-page redirect with auto-redirect on login).
- `consent_mode: 'implicit'` on the client means no portal prompt: with a live session the authz endpoint 302s straight to the redirect URI (an `explicit` client shows an interactive consent page instead). Probe gotcha: the `state` parameter must be ≥ 8 chars or Authelia rejects it as too weak.

## Ops

- **Validate before every push:**

  ```bash
  sudo docker run --rm --env-file /srv/sv01-secrets/authelia.env \
    -v /opt/sv01-config/sv01/compose/authelia:/config/authelia:ro \
    -v /srv/sv01-secrets/authelia-oidc.yml:/config/authelia-oidc.yml:ro \
    authelia/authelia:4.39.28 authelia validate-config \
    --config /config/authelia/configuration.yml --config /config/authelia-oidc.yml
  ```

- **Config mounts:** the whole `authelia/` folder is bind-mounted at `/config/authelia` (not per file). Per-file binds stay attached to the old inode when git or an editor replaces the file, so the container kept reading a stale copy for weeks.

- **Password change**: `authelia crypto hash generate argon2` → swap the hash in `users_database.yml`, update the env-file comment, push.
- Health endpoint (no login): `https://auth.oostrandpark.com/api/health` — that is also the Kuma monitor target.