---
title: Bonsai Care
type: service
description: "Bonsai Care: FastAPI + SQLite verzorgings-app voor de bonsai-collectie (collectie, notities, foto's, maandkalender per soort)."
related: [services/caddy.md, services/authelia.md, infra/nfs-storage.md]
---

# Bonsai Care

Self-hosted care planner for Robert's bonsai collection. Dutch UI, no accounts of its
own — the route sits behind Authelia.

- Source of truth: `sv01/compose/bonsai/` in the gitops repo (the app code lives in
  `app/`, mounted read-only into the container; a push lands without a rebuild).
- Route: `bonsai.oostrandpark.com` → `bonsai:8080`, `import authelia`.
- Container: `sv01-bonsai`, local build (`sv01-bonsai`), non-root uid 1000, read-only
  rootfs, `cap_drop: ALL`, `no-new-privileges`, no published ports.
- Healthcheck + `autoheal: true` on `GET /health`.

## Data

| What | Where | Why |
|---|---|---|
| SQLite DB (`bonsai.db`) | local volume `bonsai-local` → `/srv/sv01-local/bonsai` | SQLite runs in WAL mode (mmap); WAL on NFS is a corruption risk, same class as the myst/mongo crashes |
| Photos + thumbnails | NFS volume `bonsai-photos` → `/volume1/k8sv2/bonsai-photos` | grows fastest, belongs on the NAS |
| Species catalogue + calendars | `app/species_data.py` in git | seeded idempotently on startup (upsert by slug) |

Photos are normalised on upload: EXIF orientation applied, longest side 1600 px, JPEG
q85, plus a 400 px thumbnail. Accepted: jpeg/png/webp, max 15 MB per file, max 10 per
request.

The legacy JSON (`~/bonsai/verzorging.json`) was imported once with
`python -m app.seed --legacy <path>`; the importer is idempotent (skips trees that
already exist by name).

## Operations

```bash
# rebuild after a dependency bump (code-only changes need no build)
sudo docker compose --env-file /srv/sv01-secrets/sv01.env --project-name sv01 \
  -f /opt/sv01-config/sv01/compose/docker-compose.yml build bonsai
sudo docker compose ... up -d bonsai

# logs / health
sudo docker logs --tail 50 sv01-bonsai
curl -sk --resolve bonsai.oostrandpark.com:443:192.168.1.10 \
  https://bonsai.oostrandpark.com/health
```

Code-only changes: the app dir is bind-mounted, so a sync lands immediately — but
uvicorn imports modules at start, so restart the container (`docker restart sv01-bonsai`).

## DNS

`bonsai.oostrandpark.com` needs an unbound override on the LAN (Robert adds it by hand);
TLS is issued via the Caddy Cloudflare DNS-01 challenge, so no public A record is needed.

## API

JSON endpoints under `/api/`: trees, notes, care log, photos, calendar. A full list is in
the app's `README.md` (`sv01/compose/bonsai/README.md`).
