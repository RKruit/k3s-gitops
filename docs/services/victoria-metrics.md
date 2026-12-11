---
title: Metrics (VictoriaMetrics)
type: service
description: "Metric store on sv01: single-node VictoriaMetrics, push-only ingestion, 3-year retention, Grafana datasource, snapshot backup and the cache-churn pitfall."
related: [services/grafana.md, services/victoria-logs.md, infra/nfs-storage.md, infra/disaster-recovery.md]
---

# Metrics — VictoriaMetrics

One compose service, `victoria-metrics` (container `sv01-victoria-metrics`), is the
only metric store on sv01. No Prometheus, no vmagent, no vmalert: alerting is
Kuma + Beszel + n8n.

## Layout

| Piece | Detail |
|---|---|
| Image | `victoriametrics/victoria-metrics:v1.158.0` — **pinned** on 2026-12-11; diun may notify but must not swap a storage engine unattended |
| Flags | `-retentionPeriod=3y -storageDataPath=/data` |
| Port | `127.0.0.1:8428` only (loopback) |
| Data | volume `sv01_vm-data` → NFS `/volume1/k8sv2/vm-data` |
| Health | compose healthcheck `wget -qO- http://127.0.0.1:8428/health` + Kuma monitor #34 `VictoriaMetrics` (60 s) |
| Grafana | datasource `VictoriaMetrics` (uid `victoriametrics`), plain `prometheus` type, `http://victoria-metrics:8428`, `httpMethod: POST`, `timeInterval: 10s` |

## Ingestion is push-only

`/api/v1/targets` returning **0 active targets is normal** — there is no scrape
config. Samples arrive at `/api/v1/import/prometheus` from host services:
`energy_poller.py` (10 s), `daikin_metrics.py`, `host_stats.py` (5 min),
`backup_verify.py`, `daikin_price_bridge.py`.

## Snapshot backup

`sv01/scripts/vm_backup.sh`, daily at 04:10 by `vm-backup.timer`:

1. `POST /snapshot/create` → hardlink snapshot inside the store
2. `docker exec … tar -czhf` of the snapshot (the snapshot dir contains
   **symlinks**, so `-h` is required — without it the archive is ~300 bytes)
3. checks `gzip -t` and the presence of `<snap>/data/indexdb`, `data/big`, `metadata`
4. writes `/mnt/nas/hermes_shared/backups/vm/vm-<stamp>.tar.gz` (~24 MiB), keeps 7
5. pushes `vm_backup_{ok,timestamp_seconds,size_bytes,duration_seconds,files_total,archives_total}`

Note the copy lands on the **same NAS** as the volume: it protects against a bad
delete or a corrupt index, not against losing the NAS itself.

## Pitfall: deletes and past-dated pushes wipe the query cache

Every `delete_series` call and every sample older than `-search.cacheTimestampOffset`
(5 m) clears the rollup result cache. Until 2026-12-11 `energy_poller.py` did both
every 10 s (delete of stale `hour="NU"` bars + re-push of price/gas/forecast
anchors), which kept the instance permanently uncached:

```bash
docker logs --since 10m sv01-victoria-metrics 2>&1 | grep -c 'resetting rollup result cache'
```

Now deletes are gated on an actual change (hour flip, new day, revised prices,
new forecast) and the anchors are only pushed when their generation changes.
Measured before/after: 61 deletes + 61 resets per 10 min → 0.

## Useful queries

```bash
curl -s localhost:8428/api/v1/status/tsdb              # cardinality
curl -s localhost:8428/api/v1/labels                  # label names
curl -s localhost:8428/flags | grep -i retention      # flags in force
```
