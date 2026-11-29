---
title: Logs (VictoriaLogs)
type: service
description: "Central log search on sv01: VictoriaLogs + Vector collector, LogsQL, 14-day retention, Grafana dashboard 'Logs sv01'."
related: [services/grafana.md, services/uptime-kuma.md, infra/nfs-storage.md]
---

# Logs — VictoriaLogs + Vector

Two compose services added on 2026-11-29: `victoria-logs` (the store, LogsQL) and `vector` (the collector). The UI is Grafana — there is **no** Caddy route and no public DNS record.

## Why this and not Splunk/ELK/Loki

- **Splunk/ELK**: licensing, Java, multiple GB of RAM — out of proportion for one host with ~25 containers.
- **Loki**: solid and Grafana-native, but a heavier config than a single binary.
- **VictoriaLogs**: same vendor family as the already-running VictoriaMetrics, one binary, ~100-150 MB RSS, no index tuning, `LogsQL` is easy for both humans and LLMs. Plugin `victoriametrics-logs-datasource` gives Grafana a native logs panel.

## Layout

| Piece | Detail |
|---|---|
| `sv01-victoria-logs` | `victoriametrics/victoria-logs`, `-retentionPeriod=14d`, `-retention.maxDiskSpaceUsageBytes=3GiB`, loopback `127.0.0.1:9428`, data in `vlogs-data` |
| `sv01-vector` | `timberio/vector:0.49.0-alpine`, source `docker_logs` (docker socket ro), sink `http` → `/insert/jsonline` |
| Storage | **local** `/srv/sv01-local/vlogs` — deliberately not NFS: append-heavy writes plus background merges belong next to the source |
| Grafana | datasource `VictoriaLogs` (uid `victorialogs`, provisioned from `compose/grafana/provisioning/datasources/victorialogs.yml`), dashboard **Logs sv01** (folder `Logs`) |
| Kuma | monitor #31 `VictoriaLogs` — keyword `OK` on `http://127.0.0.1:9428/health`, 60 s |

The collector reads the container logs through the **docker API** (not the json files) so every record carries its container *name* instead of an id. Checkpoints live in `vector-data`; a restart therefore does not re-ingest old lines.

## Queries

```bash
# last 5 error lines
curl -s 'http://127.0.0.1:9428/select/logsql/query' \
  --data-urlencode 'query=error' --data-urlencode 'limit=5'

# log volume per container, 24 h
curl -s 'http://127.0.0.1:9428/select/logsql/stats_query' \
  --data-urlencode 'query=* | stats by (container) count() as logs'

# one service only
curl -s 'http://127.0.0.1:9428/select/logsql/query' \
  --data-urlencode 'query=container:"sv01-caddy" | limit 20'
```

`/select/logsql/stats_query` and `/stats_query_range` return Prometheus-shaped JSON, which is why a normal Prometheus datasource (or the Grafana panel type) can also chart them.

## Gotchas

- **`_time` must not be in the future.** A record with a timestamp ahead of the server clock is silently dropped — when testing with `curl`, use `date -u`.
- `-retention.maxDiskSpaceUsageBytes=3GiB` is the real safety net: retention alone would let a noisy day exceed the free space.
- The Grafana plugin is installed by `GF_INSTALL_PLUGINS` on container start and lives in the `grafana-data` volume; a plugin *update* needs a matching change here or a manual `grafana cli plugins install`.
- Keep dashboards for logs in `compose/grafana/dashboards-logs/`: the energy provider scans `/var/lib/grafana/dashboards` and would claim a dashboard placed there into the **Energy** folder (first provider that sees the file wins).
- Log-based alerting is intentionally **not** enabled yet: first learn which patterns are noise. Only then add a Grafana alert rule (and route it to the existing Telegram notification).
