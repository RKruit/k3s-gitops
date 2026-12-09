---
title: n8n (workflow automation)
type: service
description: "n8n 3.6.0 on n8n.oostrandpark.com: editor with a dedicated Postgres (local datadir), config on NFS, webhooks/forms outside the Authelia gate, and the AI Assistant on the host Ollama endpoint with a bundled code sandbox (privileged DinD runner) plus SearXNG web search."
related: [services/caddy.md, infra/nfs-storage.md, infra/secrets.md, services/uptime-kuma.md]
---

# n8n — workflow automation

`n8nio/n8n:3.6.0` (container `sv01-n8n`) with its own `postgres:18-alpine` (`sv01-n8n-postgres`) — self-hosted workflow automation at **https://n8n.oostrandpark.com**. Replaces the old k3s `n8n` namespace; this is a **fresh instance** (the k3s one stored workflows in sqlite, which is not migrated).

## Wiring

| Piece | Setting |
|---|---|
| n8n | `N8N_HOST=n8n.oostrandpark.com`, `N8N_PROTOCOL=https`, `N8N_PORT=5678`, `WEBHOOK_URL=https://n8n.oostrandpark.com/`, `N8N_PROXY_HOPS=1` (Caddy is the single hop, so webhook/rate-limit logs see the real client IP) |
| Database | `DB_TYPE=postgresdb` → `n8n-postgres:5432`, db/user `n8n` |
| Timezone | `GENERIC_TIMEZONE` + `TZ` = `Europe/Amsterdam` (cron/schedule triggers fire local time) |
| Telemetry | `N8N_DIAGNOSTICS_ENABLED=false` |
| Ports | `127.0.0.1:5678` **loopback-only** (for the MCP endpoint; unreachable from LAN/internet) + everything else through Caddy |

### Storage split (deliberate)

- **`n8n-pg-data` → `/srv/sv01-local/n8n-pg` (local disk, `70:70` mode `700`)**: the Postgres datadir. A relational database on NFS is fsync/locking trouble (the same failure class as the mmap crashes that moved MystNodes and Komodo-mongo to local disk). Postgres 18 also moved its default datadir, so `PGDATA=/var/lib/postgresql/data` is pinned explicitly to match the volume mount.
- **`n8n-data` → `/volume1/k8sv2/n8n-data` (NFS)**: `/home/node/.n8n` — n8n config plus the **encryption key** that decrypts stored credentials. Small files, no mmap; keeping it on NFS means the key survives a host rebuild.

!!! warning "Back up the encryption key or credentials are lost"
    Stored credentials are encrypted with `N8N_ENCRYPTION_KEY` from `/srv/sv01-secrets/n8n.env` (also cached in `/home/node/.n8n/config`). Restoring a database dump without that key yields an instance that cannot decrypt any credential.

### Why Postgres and not the default sqlite

n8n ships sqlite as the default. sqlite in WAL mode is mmap-based, and this host has already lost a daemon to mmap-on-NFS (`bbolt` SIGBUS). Postgres is also n8n's recommended production backend, and it keeps the workflow data out of the container volume.

## SSO gate

The Caddy route is split:

- `handle /webhook/*` and `handle /form/*` → `reverse_proxy n8n:5678` **without** `forward_auth`. External systems and public form visitors cannot present an Authelia cookie; gating those paths would make every webhook return a login page.
- everything else (editor, REST API) → `import authelia` **plus** n8n's own owner account (n8n has no free OIDC/SSO — SAML/OIDC is an enterprise feature).

Consequence: a webhook URL is a public URL. Give each webhook workflow its own secret (unguessable path segment, or a Header Auth credential), and keep `/webhook-test/*` in mind — test URLs are only reachable while the editor is listening and stay behind the wall.

## First login

1. Browse to https://n8n.oostrandpark.com (Authelia → n8n setup).
2. n8n asks to create the **owner account** (email + name + password). This account is local to n8n, separate from Authelia — use the same email for clarity, but the password is n8n's own.
3. Account password resets are not self-service by email (no SMTP configured here): reset via CLI, e.g. `sudo docker exec -it sv01-n8n n8n user-management:reset`.

## n8n Assistant (AI) — enabled 2026-12-08

| Variable | Value |
|---|---|
| `N8N_ENABLED_MODULES` | `instance-ai` (the module that ships the Assistant UI) |
| `N8N_INSTANCE_AI_ENABLED` | `true` — forces the feature on and overrides the **Settings → Assistant** toggle |
| `N8N_INSTANCE_AI_MODEL` | `deepseek-v4.1-flash:cloud` — the pro variant is dearer per token and was swapped for flash by Robert's call |
| `N8N_INSTANCE_AI_MODEL_URL` | `http://192.168.1.10:11434/v1` (host Ollama, OpenAI-compatible) |
| `N8N_INSTANCE_AI_MODEL_API_KEY` | `ollama` — Ollama ignores the value, but n8n only treats an endpoint as configured when *some* key or URL is present |
| `N8N_INSTANCE_AI_MODEL_API_FORMAT` | `chat` — Ollama serves chat completions, not the OpenAI *Responses* API; `auto` can probe the wrong one |
| `N8N_INSTANCE_AI_SANDBOX_ENABLED` | `true` — bundled sandbox stack on the compose network |
| `N8N_INSTANCE_AI_SANDBOX_PROVIDER` | `n8n-sandbox` |
| `N8N_SANDBOX_SERVICE_URL` | `http://sandbox-api:8080` |
| `N8N_SANDBOX_SERVICE_API_KEY` | from `/srv/sv01-secrets/n8n-sandbox.env`; must match a value in `SANDBOX_API_KEYS` |
| `N8N_INSTANCE_AI_SEARXNG_URL` | `http://searxng:8080` (web search) |

- **Why a local endpoint**: no API key and no per-token cost, and the model sits one hop away on the host. The container reaches it directly (`sudo docker exec sv01-n8n wget -qO- http://192.168.1.10:11434/v1/models`); tool-calling was verified for `deepseek-v4-pro`, `glm-5.3`, `kimi-k3` and `deepseek-v4.1-flash` before picking one; the instance runs the cheapest workable option, `deepseek-v4.1-flash`.
- **They are Ollama *cloud* models**: prompts leave the LAN through Ollama's cloud backend (the same path Hermes uses). Nothing goes to Anthropic/OpenAI/OpenRouter, but "local" here means "self-managed gateway", not "runs on sv01". For a strictly on-box model, pull a non-cloud tag and change `N8N_INSTANCE_AI_MODEL`.
### Sandbox stack (code execution + knowledge base)

Four extra containers, all internal to the compose network (no published ports, no Caddy route):

| Container | Image | Role |
|---|---|---|
| `sv01-n8n-sandbox-certs` | `n8n-sandbox-service-api:1.18.1` | one-shot init: mints the mTLS material into the `sandbox-tls` volume (`SAN`s = the service names `sandbox-api` / `sandbox-runner-1`) |
| `sv01-n8n-sandbox-api` | `n8n-sandbox-service-api:1.18.1` | control plane n8n talks to (`:8080` REST, `:9090` gRPC runner registry); sqlite state at `/var/lib/n8n-sandbox-api` |
| `sv01-n8n-sandbox-runner` | `n8n-sandbox-service-runner-dind:1.18.1` | `privileged` Docker-in-Docker: starts one throwaway `n8n-sandbox-service-sandbox` container per task |
| `sv01-n8n-searxng` | `searxng/searxng:latest` | web-search backend with the JSON API enabled (`sv01/compose/searxng/settings.yml`) |

!!! warning "The runner is root-equivalent on sv01"
    `sandbox-runner-1` runs privileged with its own Docker daemon (upstream calls this dev/test-grade). Code that escapes a sandbox reaches the host, and the host also runs Hermes and every other service. Accepted by Robert on 2026-12-08 after being told; the compensating controls are: no published ports, reachable only on `sv01_default`, `deploy.resources.limits` (4 GB / 2 CPU for the runner), log rotation, and mTLS between api and runner. The alternative (Kubernetes + Sysbox, or Daytona) needs infrastructure sv01 doesn't have.

- Secrets: `/srv/sv01-secrets/n8n-sandbox.env` (rkruit 600) — `SANDBOX_API_KEYS`, `SANDBOX_API_RUNNER_API_KEY`, `SANDBOX_RUNNER_API_KEYS`, `SANDBOX_RUNNER_REGISTRATION_TOKEN` = `SANDBOX_API_RUNNER_REGISTRATION_TOKEN`, `N8N_SANDBOX_SERVICE_API_KEY`, `SEARXNG_SECRET`. The n8n service mounts both secret files.
- Verification: `sudo docker exec sv01-n8n wget -qO- http://sandbox-api:8080/healthz` → `{"status":"ok"}`; api log line `runner registered` (with the runner's client cert serial) and runner log `sandbox images ready`; `sudo docker logs sv01-n8n | grep Sandbox` → `Sandbox: enabled=true provider=n8n-sandbox`; SearXNG JSON: `sudo docker exec sv01-n8n wget -qO- 'http://searxng:8080/search?q=test&format=json'`.
- Version pin: api/runner/sandbox images share one `n8n-sandbox-service` release (`1.18.1`); bump all three together (also `SANDBOX_RUNNER_DOCKER_SANDBOX_IMAGE`).

- **Web search**: SearXNG is live and rate-limited rather than key-based; `INSTANCE_AI_BRAVE_SEARCH_API_KEY` (deliberately **without** the `N8N_` prefix) would take priority if a key is ever added.
- **Check the wiring**: `curl -sk --resolve n8n.oostrandpark.com:443:192.168.1.10 https://n8n.oostrandpark.com/rest/settings` → `activeModules` must contain `instance-ai`; `/rest/assistant/settings` returning **401** means the Assistant routes are mounted (404 = module not loaded); `sudo docker exec sv01-n8n env | grep INSTANCE_AI` shows the effective values.

## Code nodes / task runners

Code nodes run in n8n's **internal** task runner (`N8N_RUNNERS_MODE` default `internal`): the process is a child of the n8n container, no extra container; `N8N_RUNNERS_MODE=external` is deprecated-but-working and would need a separate runner process. This is a different mechanism from the Assistant sandbox described above (the sandbox executes *Assistant*-generated code, not workflow Code nodes).

## Building workflows from an AI agent (instance-level MCP)

n8n exposes an MCP server at `/mcp-server/http`; Hermes uses it to create, edit, test and run workflows (and data tables) instead of the built-in assistant, which has no memory across sessions.

- **Enable**: Settings → Instance-level MCP → *Enable MCP access* (DB flag `mcp.access.enabled`), then Connect → API key tab → copy the token. The token is a 272-char JWT with `aud: mcp-server-api`; the public `/api/v1` rejects it (400) — that is the wrong audience, not a broken key.
- **Reach it locally**: Hermes runs as a host process, not on the compose network, so `sv01-n8n` publishes `127.0.0.1:5678` only. Use `http://127.0.0.1:5678/mcp-server/http`; no Caddy route, no Authelia bypass, nothing bound to the LAN.
- **Token storage**: `/srv/sv01-secrets/n8n-mcp.env` (`N8N_MCP_TOKEN`, 600). The MCP client keeps its own copy at `~/.mcporter/mcporter.json` (600) — mcporter expands `${VAR}` at persist time, so the secret is inlined there; rotate both together.
- **Client**: `mcporter` (via `npx`). Config lives at `~/.mcporter/mcporter.json` — *not* `config.json`, which is silently ignored and shows up as "Unknown MCP server".
- **Useful tools**: `search_workflows`, `create_workflow`/`update_workflow`, `execute_workflow` (`mode: manual` runs the unpublished version), `get_user_preferences` (n8n's agentic preferences — fill these so even the built-in assistant follows conventions), data-table tools, skills/agents tools. 74 tools in total on 3.6.0.
- **Per-workflow gate**: `search_workflows` sees previews of everything, but reading full data, executing or editing needs the workflow switched to `availableInMCP` (Workflows enabled page). Newly created workflows start with it off.
- Pitfall: hand-rolled `curl` against the endpoint is a quoting trap (long JWT in a shell header, and a dropped `Content-Type` surfaces as `415`/`400` with an empty body). Use a real MCP client.

## Workflows

| Flow | Schedule | What it does |
|---|---|---|
| `Energie - dagrapport` | daily 07:00 | yesterday's energy books from VictoriaMetrics: grid in/out, battery kWh + saved € (`battery_discharge_eur − battery_charge_eur`), SOC range, PV, gas, cost, feed-in |
| `Watchdog - dataversheid` | every 15 min | alarms when `energy_poller_last_push_ts`, `forecast_weather_age_s` or `nextenergy_prices_tomorrow_age_s` go stale; alert/recovery only on transition, state stored as `watchdog_bad{check}` in VictoriaMetrics, pushed **before** the Telegram gate |
| `Dagrapport - homelab` | daily 08:00 | load/RAM/disk, running containers + any `docker_container_problem`, battery SOC, current price, cheapest and dearest hour of today |

Folders: `Energie`, `Monitoring`, `Earnapp`. All three send to Telegram chat `7049024558` through the `Telegram account` credential.

## Operations

- **Logs**: `sudo docker logs -f sv01-n8n`; central search in Grafana → *Logs sv01* (VictoriaLogs, `container_name:sv01-n8n`).
- **Upgrade**: the image is **pinned** (n8n migrates its database on start and major versions have breaking changes). Bump the tag in `sv01/compose/docker-compose.yml`, commit, push; the sync unit recreates the container and n8n migrates itself. Take a `pg_dump` first for major bumps:
  `sudo docker exec sv01-n8n-postgres pg_dump -U n8n n8n | gzip > /srv/sv01-backup/n8n-$(date +%F).sql.gz`
- **Health**: `GET /healthz` inside the container (used by the healthcheck); Kuma monitor *n8n* watches the public route (302-tolerant: anonymous hits bounce off the Authelia wall). Label `autoheal=true` restarts the container when the healthcheck fails.
- **DB check**: `sudo docker exec sv01-n8n-postgres psql -U n8n -d n8n -c '\dt'`.

## Gotchas

- Postgres runs as `user: "70:70"` on purpose: the official image drops privileges via `gosu`, which spins in a `sched_yield()` loop under this host's AppArmor/docker-default profile (same trap as mongo). Starting as the postgres uid skips the gosu branch.
- 🚨 `security_opt: apparmor=unconfined` on `n8n-postgres` is mandatory on this host: with the stacked `docker-default//&unconfined` profile *every* backend hangs in state `authentication` (no `DENIED` in dmesg, 0 % CPU, no logs beyond "server started"). Verified 2026-12-08 — the identical image starts instantly once AppArmor confinement is dropped. Compensating controls: non-root uid, `cap_drop: ALL`, `no-new-privileges`, no published ports. If a future host fix lands, remove the flag and re-test before dropping it.
- A half-initialized datadir from such a failed boot cannot be repaired by restarting: the entrypoint skips initdb on a non-empty `PGDATA`, so the `n8n` role/database never get created. Empty `/srv/sv01-local/n8n-pg` (container stopped) and let it initialise again.
- 🚨 The sandbox API refuses to boot with `SANDBOX_API_RUNNER_API_KEY must be set` even though upstream's sample `.env` only ships `SANDBOX_RUNNER_API_KEYS` (plural, the *runner* side of the same secret). The API needs the singular name with the identical value — that is why the secret file carries both.
- 🔁 Changing `/srv/sv01-secrets/n8n-sandbox.env` requires **recreate**, not restart: `docker compose up -d --force-recreate sandbox-api` (a plain `docker restart` keeps the old `env_file` values, and the api crash-loops on the stale config).
- `N8N_ENABLED_MODULES=instance-ai` does **not** strip the other modules: `/rest/settings` → `activeModules` still lists `agents`, `knowledge`, `insights`, … alongside `instance-ai`.
- When a docs page lags the release, read the defaults straight out of the image: `@n8n/config/dist/configs/instance-ai.config.js` holds every `N8N_INSTANCE_AI_*` name, its type and its default (that is how `MODEL_API_FORMAT` — `auto|responses|chat` — was found).
- The boot line `Last session crashed` came from this morning's failed first boot (Postgres never created the database); n8n clears the journal on a clean stop, and the journal is empty now.
- License: the **free registered-community key** entered through the UI (2026-12-09) — it legitimises `instance-ai`/agents but unlocks none of the enterprise set: no SSO/OIDC, no RBAC/projects, no external secrets, no source control. Access control therefore stays where it is: the Authelia gate in front of the editor. The SDK issues a 10-day cert and renews it by calling home; `cert state ... isValid=true ... enabledFeatures=6` + `license successfully activated` in the logs is the proof, and `wget --spider https://n8n.io` from the container confirms the renewal path works. No restart needed for renewals; block egress to n8n for more than ~10 days and the licensed features drop off.
- 🔁 Restarts are **not graceful** on this host: `[FATAL tini (1)] Unexpected error when forwarding signal: 'Permission denied'` means tini cannot deliver SIGTERM to node, so n8n records "Last session crashed" on the next boot and in-flight executions are lost. Same AppArmor/signal weirdness as the postgres socket hang. Restart when nothing is running.
- The container is on the default compose network only; there is no LAN port. Local debugging is `sudo docker exec sv01-n8n wget -qO- http://127.0.0.1:5678/healthz`.
- Workflows that need to reach LAN hosts (Homey, Mosquitto, Ollama) run inside the container network — 192.168.1.0/24 is reachable directly, no proxy.
