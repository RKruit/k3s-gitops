---
title: ntfy (push notifications)
type: service
description: "Self-hosted push server on sv01 for monitoring alerts: deny-all auth with access tokens, no Authelia (app clients), Kuma native + Beszel via Shoutrrr."
related: [services/uptime-kuma.md, services/beszel.md, services/caddy.md, runbooks/caddy-new-site.md]
---

# ntfy — push notifications

`ntfy` (`binwiederhier/ntfy:v2.39.0`, container `sv01-ntfy`) is the push channel
for monitoring alerts: Kuma POSTs to it natively, Beszel through a Shoutrrr URL,
and the ntfy app on the phone subscribes to one topic. It replaced the Telegram
bot for alerts on 2026-12-26: the Telegram notification (id 1) was unlinked from
every monitor that day and the object is dormant, so re-enabling is one line in
`LINKED_NOTIFS`. The Hermes webhook (12) still drives the triage agent — and
that agent still *answers* on Telegram, which is a separate channel from Kuma's
notifications.

Why ntfy: it is self-hosted (no account, no vendor holding the alert stream),
Kuma supports it out of the box, and one topic is enough for the whole stack.

## Layout

| Piece | Detail |
|---|---|
| Image | `binwiederhier/ntfy:v2.39.0` (diun notifies, `autoheal` on the healthcheck) |
| Config | `sv01/compose/ntfy/server.yml` — mounted as a **directory** (`./ntfy:/etc/ntfy:ro`) |
| Data | volume `sv01_ntfy-data-local` → `/srv/sv01-local/ntfy` (sqlite: `cache.db` + `user.db`, deliberately **not** on NFS) |
| Port | `127.0.0.1:8085:80` (loopback; Kuma runs host-net and publishes over loopback) |
| Route | `ntfy.oostrandpark.com` → `ntfy:80`, Let's Encrypt via DNS-01 |
| Health | `/v1/health` + compose healthcheck + Kuma monitor #36 `ntfy` |

## Auth: deny-all plus one access token

`auth-default-access: deny-all`, `enable-signup: false`. One regular user
`rkruit` with `rw` on the single topic; every client — the phone app, Kuma,
Beszel — authenticates with the same **access token** (tokens can be revoked
individually, which a shared password cannot).

Credentials live outside git in `/srv/sv01-secrets/ntfy.env`
(`NTFY_USER`, `NTFY_PASSWORD`, `NTFY_TOPIC`, `NTFY_TOKEN`, `NTFY_URL`).
Manage users/tokens with `sudo docker exec sv01-ntfy ntfy user …` /
`… ntfy token add rkruit`; the database is `/var/lib/ntfy/user.db`.

## Why this route is NOT behind Authelia

Every UI route on sv01 sits behind the `import authelia` forward-auth wall. ntfy
is the deliberate exception:

- app clients send `Authorization: Bearer <token>`; the snippet strips
  `Authorization` on the authz subrequest (`header_up Authorization ""`), which
  is written for bare app tokens but leaves ntfy's own check to the app anyway;
- an anonymous request gets a **302 to the portal**, which an ntfy app cannot
  follow — pushes would silently stop.

The wall is replaced by ntfy's own deny-all auth: without a token the service
returns 403 and there is no login page to attack. Verified behaviour:
anonymous publish → 403, token publish → 200.

## Wiring

**Kuma** — notification `ntfy sv01` (id 13), type `ntfy`,
`ntfyserverurl: http://127.0.0.1:8085` (loopback, so the alert path never
depends on DNS or a certificate), `ntfyAuthenticationMethod: accessToken`,
priority 4, priority 5 for down. Linked to every monitor through
`kuma-add-monitors.py` (`LINKED_NOTIFS` = 12 webhook + 13 ntfy; Telegram id 1 is deliberately out since 2026-12-26).

**Beszel** — `settings.webhooks` holds two Shoutrrr URLs: the triage relay
(`generic://172.18.0.1:8650/…&disabletls=yes`) and
`ntfy://:<token>@ntfy:80/<topic>?scheme=http`. The compose service name works
because the hub is on the same network; TLS is terminated at Caddy and the
loopback publish is host-only, so an in-network plain-HTTP POST is the shortest
path. `POST /api/beszel/test-notification` with that URL returns
`{"err": false}`.

## Reaching the phone: through the Cloudflare tunnel

`ntfy.oostrandpark.com` does **not** ride the LAN DNS trick the other hostnames
use. It is published through the existing CF tunnel `sv01-hooks`, so the app
works anywhere — no Tailscale, no certificate on the origin:

```
ntfy.oostrandpark.com CNAME 36da8963-….cfargotunnel.com (proxied)
  → CF edge (TLS terminates here)
  → cloudflared container (host-net)
  → ingress rule in sv01/compose/cloudflared/config.yaml
  → http://localhost:8085  (the ntfy loopback publication — Caddy is not in this path)
```

Consequences worth knowing:

- TLS is Cloudflare's; ntfy itself serves plain HTTP on the loopback and runs
  with `behind-proxy: true` + `base-url: https://ntfy.oostrandpark.com`.
- `web-root: disable` — with the hostname publicly reachable, a browser GET on
  `/` returns 404 instead of a login shell. Clients only touch `/v1/…`.
- Anonymous access is still 403 on both publish and read (`deny-all`); the only
  thing the internet can reach is an endpoint that rejects everything without
  the token.
- The path is not latency-critical in a painful way: a health check through the
  edge measured 17–27 ms from sv01 (edge ams06/ams08/ams15).
- Alerts themselves never use this path: Kuma publishes to `127.0.0.1:8085`,
  Beszel to `ntfy:80` inside the compose network. A tunnel or DNS problem makes
  the phone quiet, not the alert route broken.
- The Caddy route for the same hostname still exists and still works for any
  resolver that maps the name to 192.168.1.10 — harmless, and the fallback if
  the tunnel is ever pulled. Keep both in sync when the service changes.

Renewing/rotating: the CNAME plus the ingress rule are the two moving parts
(ingress in git, DNS in the CF zone). Nothing else references the hostname.

## Connecting the phone app

The app's subscription dialog only offers a username/password pair (the
"access token" field lives in `Settings → Advanced → Custom headers` in some
builds only). Two combinations work, verified against the live server:

| Username | Password | Result |
|---|---|---|
| *(empty)* | `tk_…` access token | **200** — token semantics through the simple dialog |
| `rkruit` | the real password | 200 |
| `rkruit` | `tk_…` access token | **401** — the server reads a token only from a Bearer header or from Basic auth with an *empty* username |

So: leave the username field empty and paste the token as the password, or fill
in both real credentials — never mix them. Server `https://ntfy.oostrandpark.com`,
topic as in `NTFY_TOPIC`. A wrong topic subscribes silently to an empty topic, so
a quiet phone with a healthy server usually means a typo.

Confirmation that it worked: the server logs `subscribers=1` in the per-minute
stats line and the token's `accessed from` timestamp moves.

## Verification

```bash
# liveness over loopback and over Caddy (cert issuance takes ~30-60 s once)
curl -s http://127.0.0.1:8085/v1/health
curl -s --resolve ntfy.oostrandpark.com:443:192.168.1.10 https://ntfy.oostrandpark.com/v1/health

# publish with the token, read the topic back
TOKEN=$(sudo grep ^NTFY_TOKEN= /srv/sv01-secrets/ntfy.env | cut -d= -f2)
TOPIC=$(sudo grep ^NTFY_TOPIC= /srv/sv01-secrets/ntfy.env | cut -d= -f2)
curl -s -H "Authorization: Bearer $TOKEN" -d 'test' http://127.0.0.1:8085/$TOPIC
curl -s -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:8085/$TOPIC/json?poll=1&since=1h"
```

`messages` older than `cache-duration` (12 h) are dropped from the cache; the
app keeps its own history.
