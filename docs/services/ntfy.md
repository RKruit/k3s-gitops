---
title: ntfy (push notifications)
type: service
description: "Self-hosted push server on sv01 for monitoring alerts: deny-all auth with access tokens, no Authelia (app clients), Kuma native + Beszel via Shoutrrr."
related: [services/uptime-kuma.md, services/beszel.md, services/caddy.md, runbooks/caddy-new-site.md]
---

# ntfy — push notifications

`ntfy` (`binwiederhier/ntfy:v2.39.0`, container `sv01-ntfy`) is the push channel
for monitoring alerts: Kuma POSTs to it natively, Beszel through a Shoutrrr URL,
and the ntfy app on the phone subscribes to one topic. It replaces the Telegram
bot for alerts; Telegram stays wired up in parallel until the new channel has
proven itself for a while.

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
`kuma-add-monitors.py` (`LINKED_NOTIFS` = 1 Telegram, 12 webhook, 13 ntfy).

**Beszel** — `settings.webhooks` holds two Shoutrrr URLs: the triage relay
(`generic://172.18.0.1:8650/…&disabletls=yes`) and
`ntfy://:<token>@ntfy:80/<topic>?scheme=http`. The compose service name works
because the hub is on the same network; TLS is terminated at Caddy and the
loopback publish is host-only, so an in-network plain-HTTP POST is the shortest
path. `POST /api/beszel/test-notification` with that URL returns
`{"err": false}`.

## Reaching the phone

The app needs `https://ntfy.oostrandpark.com` plus the token. That hostname is
LAN-only: public DNS for `*.oostrandpark.com` resolves to `192.168.1.10` (the
Caddy box), so the app works at home and, away from home, only while Tailscale
is active — sv01 advertises `192.168.1.0/24`, so the same name and cert keep
working over the tunnel. Alerts to Kuma and Beszel are unaffected by this: they
publish over loopback/compose DNS.

Publishing the route through the Cloudflare tunnel instead would make it work
anywhere without Tailscale, at the cost of exposing the topic endpoint to the
internet (token-only). Not enabled by default — private-IP DNS is the house
pattern.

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
