---
title: Matrix (chat)
type: service
description: "Self-hosted Matrix homeserver (Synapse) + Element Web: private chat with the agent, no third party."
related: [services/caddy.md, services/hermes.md, services/uptime-kuma.md]
---

# Matrix — self-hosted chat

Synapse homeserver plus an Element Web client, so the agent can be reached in a
normal chat app without handing the conversation to a third party. Chosen
2026-12-27 as the interactive counterpart of ntfy (which carries the alerts and
stays the noisy channel).

## Design

- **Closed server.** `enable_registration: false`, federation is switched off in
  two places: the listener only advertises the `client` resource (no federation
  endpoints), and `trusted_key_servers: []` prevents key lookups at matrix.org.
  There is no `8448` port, no `.well-known` delegation to another host and no
  public DNS record — `matrix.oostrandpark.com` resolves on the LAN only.
- **Database.** Dedicated `matrix-postgres` (datadir **local** in
  `/srv/sv01-local/matrix-pg`; Postgres on NFS is unreliable) — this is a second
  Postgres next to n8n's, on purpose: neither is shared.
- **Data.** `matrix-data` (homeserver.yaml, signing key, `media_store`) lives on
  NFS like every other service, but outside git because it holds secrets. NFS
  root-squash means the files stay owned by `polkitd`; they are mode 644 and the
  container runs as uid `991` (the image's own user).
- **Clients.** Element Web on element.oostrandpark.com behind Authelia, and
  Element X (Android/iOS) pointed straight at the homeserver. Away from home the
  homeserver is reachable over Tailscale only, by design.
- **Agent connection.** The Hermes gateway runs on the host, not in the compose
  network, so Synapse publishes `127.0.0.1:8008` (loopback only) and the adapter
  talks to `http://127.0.0.1:8008` — no DNS/TLS dependency in the agent path.

## Container pitfalls on this host

- 🚨 The image's entrypoint chowns `/data` when it runs as root, and that step
  **hangs forever on this NFS mount** (seen 2026-12-27: the container sat on
  `Setting ownership on /data to 991:991`). Run it as `user: "991:991"`; then the
  chown branch is skipped.
- The Postgres container needs `security_opt: [apparmor=unconfined]`,
  `user: "70:70"` and `cap_drop: ALL` — same apparmor/gosu stack as
  [n8n](n8n.md); without it every backend hangs in `authentication`.
- Element Web is mounted as a **single file** (`./element/config.json:/app/config.json:ro`):
  the image runs as user `nginx` and `/app` is root-owned, so a copy-at-start wrapper
  fails (`cp: can't create '/app/config.json': File exists`). The file-bind means an
  inode swap after a git push is invisible to the container — re-create it
  (`sudo docker compose … up -d --force-recreate element`) after changing that file.
- 🚨 Synapse refuses a database whose collation is not `C`
  (`IncorrectDatabaseSetup: Database has incorrect collation of 'en_US.utf8'`). The
  Postgres service therefore carries `POSTGRES_INITDB_ARGS: "--encoding=UTF8 --locale=C"`.
  That only applies at `initdb`: if the datadir was initialised before that line
  existed, it must be emptied (the DB is empty anyway at that point) and Postgres
  restarted — `allow_unsafe_locale: true` is the wrong kind of fix here.

## First-time setup (once)

1. Create the volumes' directories: `matrix-data` on the NAS
   (`/volume1/k8sv2/matrix-data`, mode 777 **before** the first apply) and
   `/srv/sv01-local/matrix-pg` owned by `70:70` (mode 700).
2. Secrets outside git: `/srv/sv01-secrets/matrix.env` (rkruit, mode 600) with
   `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`.
3. Generate the homeserver config (writes into the NFS data dir):

   ```bash
   sudo mount -t nfs4 -o rw,hard,timeo=600 192.168.1.2:/volume1/k8sv2/matrix-data /mnt/prep
   sudo docker run --rm --user 991:991 -v /mnt/prep:/data \
     -e SYNAPSE_SERVER_NAME=matrix.oostrandpark.com -e SYNAPSE_REPORT_STATS=no \
     matrixdotorg/synapse:v1.167.1 generate
   sudo python3 /opt/sv01-config/sv01/scripts/matrix-configure.py /mnt/prep/homeserver.yaml
   sudo umount /mnt/prep
   ```

   `matrix-configure.py` is idempotent and switches the generated sqlite config to
   Postgres, sets `public_baseurl`/`serve_server_wellknown`, closes registration and
   strips federation resources. The secrets that `generate` wrote (macaroon,
   form_secret, registration_shared_secret, signing key) are left untouched.
4. Start the stack, then create **two** accounts (registration is closed, so this
   goes through the registration shared secret). Robert is the human admin; the agent
   gets its own account, because the adapter logs in as itself and answers DMs —
   one shared account would echo the user's own messages back:

   ```bash
   sudo docker exec -it sv01-matrix-synapse register_new_matrix_user \
     -c /data/homeserver.yaml -u rkruit -a http://127.0.0.1:8008           # human, admin
   sudo docker exec -it sv01-matrix-synapse register_new_matrix_user \
     -c /data/homeserver.yaml -u hermes --no-admin http://127.0.0.1:8008  # agent
   ```

   Change both passwords in Element afterwards (Settings → General → Change password);
   the generated ones live in `/srv/sv01-secrets/matrix.env` (rkruit, 600).
5. Hand the agent the bot's token: log in over the loopback API as `@hermes`
   (`POST /_matrix/client/v3/login`), set its display name to `Hermes`, then put
   `MATRIX_HOMESERVER=http://127.0.0.1:8008`,
   `MATRIX_ACCESS_TOKEN=<bot token>` and
   `MATRIX_ALLOWED_USERS=@rkruit:matrix.oostrandpark.com` in `~/.hermes/.env` and
   restart the gateway **from a shell outside the gateway** (the agent's own
   lifecycle guard blocks it from inside). The adapter enables itself as soon as
   those variables are present — no `platforms.matrix` block is needed. Robert then
   opens a DM with `@hermes`.

## Verification

```bash
curl -s http://127.0.0.1:8008/health                 # {"status":"ok"}
curl -sk --resolve matrix.oostrandpark.com:443:192.168.1.10 \
  https://matrix.oostrandpark.com/_matrix/client/versions
curl -sk --resolve matrix.oostrandpark.com:443:192.168.1.10 \
  https://matrix.oostrandpark.com/.well-known/matrix/client
```

The first https request after a Caddyfile change can fail while the DNS-01
certificate is issued (~30-60 s) — retry. Element X needs nothing more than the
hostname; `serve_server_wellknown: true` answers the `.well-known` lookup itself.

## Notes

- Media (images the agent sends) lands in `media_store` on the NAS; `max_upload_size`
  is 50M. Retention is unlimited — prune with Synapse's admin API if it ever grows.
- Room invites from the agent arrive as normal Matrix invites; allow the user in
  `MATRIX_ALLOWED_USERS` or the adapter ignores the DM.
- Backups: `matrix-data` is on the NFS export that the NAS snapshot covers;
  `matrix-pg-data` is local — dump it (`pg_dump`) if you want it in the backup set.
