# Bonsai Care

Self-hosted, single-user care planner for a bonsai collection. The UI is in Dutch and is
server-rendered with FastAPI + Jinja2; there is no build step and no client-side framework.
Authentication is intentionally out of scope (put the app behind Authelia or a similar reverse
proxy).

## Features

- Collection dashboard with photos, species, indoor/outdoor and this month's tasks.
- Tree detail: monthly do/avoid list, derived warnings (repot window, wire age, fertilizing after
  repotting), notes timeline, care log, photo gallery with lightbox, edit/archive/delete.
- Year calendar per month, grouped by species family, with completed care actions checked off.
- Species catalogue with a full 12-month calendar for every species.
- JSON API for trees, notes, care log, photos and the calendar.
- SQLite storage (WAL) and local photo files; no external services.

## Requirements

- Python 3.12
- [uv](https://docs.astral.sh/uv/)

## Setup

```bash
uv venv --python 3.12 .venv
. .venv/bin/activate
uv pip install -r requirements.txt
```

The database schema is created and the species catalogue is seeded automatically on startup.
To do it explicitly (and optionally import legacy data):

```bash
python -m app.seed
python -m app.seed --legacy /path/to/verzorging.json
python -m app.seed --reset --legacy /path/to/verzorging.json   # start from an empty database
```

The legacy importer is idempotent: trees are matched by name, existing trees and their notes are
left alone, and unmapped species fall back to a family default.

## Run

```bash
. .venv/bin/activate
uvicorn app.main:app --host 0.0.0.0 --port 8099
```

Open <http://localhost:8099/>. The health check is at `/health` and returns `ok`.

## Configuration

| Variable       | Default            | Purpose                                  |
| -------------- | ------------------ | ---------------------------------------- |
| `BONSAI_DB`    | `data/bonsai.db`   | Path to the SQLite database file.        |
| `BONSAI_PHOTOS`| `data/photos`      | Directory for uploaded photos and thumbs.|

Defaults are resolved relative to the project directory; environment values may be absolute or
relative to the current working directory. The photo directory contains `thumbs/` for 400 px
thumbnails.

## Data locations

- `data/bonsai.db` — SQLite database (species, trees, notes, care log, photo metadata).
- `data/photos/` — processed JPEG uploads (`{uuid}.jpg`).
- `data/photos/thumbs/` — thumbnail JPEGs (`{uuid}_thumb.jpg`).

Both `data/` paths are gitignored. Uploads are limited to JPEG/PNG/WebP, 15 MB per file and 10
files per request; images are EXIF-rotated, downscaled to 1600 px and stripped of metadata.

## Tests

```bash
. .venv/bin/activate
pytest -q
```

The tests use a temporary database and cover pages, the JSON API, notes, care log, photo upload
and validation, archiving and deletion.
